# SPDX-License-Identifier: MPL-2.0
"""The Hyprland session and the user manager: xx-wm-hyprland-session runs
Hyprland as its child, xx-wm-hyprland-init imports the environment and
starts xx-wm-hyprland-session.target, and the session script stops it when
Hyprland exits, however it exits, and again before the next Hyprland.

Everything runs on a PATH holding only fakes (systemctl,
dbus-update-activation-environment, Hyprland, xx-wm, hyprctl) and a few
harmless tools: the real user manager, D-Bus and compositor are never
reached. HYPRLAND_INSTANCE_SIGNATURE and WAYLAND_DISPLAY never come from
the host."""
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

HYPR = Path(__file__).resolve().parent.parent / 'hypr'
SESSION = HYPR / 'session'
TARGET = SESSION / 'xx-wm-hyprland-session.target'

TOOLS = ('python3', 'mkdir', 'chmod', 'mv', 'ln', 'dirname', 'cat', 'sleep', 'readlink',
         'timeout')

# Each fake appends one line, `<name> <args>`, to $CALLS.
RECORD = '#!/bin/sh\nprintf "%s\\n" "${0##*/} $*" >>"$CALLS"\n'

# A Hyprland that does what the real one does at its first frame: runs the
# init script (the `hyprland.start` hook) with its display variables set.
# FAKE_HYPR picks the ending: exit (default), crash (SIGKILL itself) or
# wait (until TERM).
FAKE_HYPRLAND = '''#!/bin/sh
printf "%s\\n" "Hyprland $* stdin=$(readlink /proc/$$/fd/0)" >>"$CALLS"
WAYLAND_DISPLAY=wayland-7 HYPRLAND_INSTANCE_SIGNATURE=sig-7 \\
    /bin/sh "$XX_WM_LIBEXEC/xx-wm-hyprland-init"
case ${FAKE_HYPR:-exit} in
    crash) kill -KILL $$ ;;
    wait)
        trap 'printf "%s\\n" "Hyprland got TERM" >>"$CALLS"; exit 0' TERM
        : >"$CALLS.ready"
        while :; do sleep 0.05; done ;;
esac
'''


def _bin(tmp: Path, *, dbus: bool = True, systemctl: bool = True) -> Path:
    bin_dir = tmp / 'bin'
    bin_dir.mkdir()
    for tool in TOOLS:
        path = shutil.which(tool)
        assert path, tool
        (bin_dir / tool).symlink_to(path)
    fakes = {'Hyprland': FAKE_HYPRLAND, 'xx-wm': RECORD, 'hyprctl': RECORD}
    if systemctl:
        fakes['systemctl'] = RECORD
    if dbus:
        # Records the values it was handed too, as the real one reads them.
        fakes['dbus-update-activation-environment'] = RECORD + (
            'for v in "$@"; do case $v in --*) ;; *) eval "printf \'  %s=%s\\\\n\' $v \\"\\$$v\\"" '
            '>>"$CALLS" ;; esac; done\n')
    for name, text in fakes.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    return bin_dir


def _env(tmp: Path, bin_dir: Path, *, systemd: bool = True, **extra: str) -> dict[str, str]:
    run_dir = tmp / 'run-systemd'
    if systemd:
        run_dir.mkdir(exist_ok=True)
    (tmp / 'home').mkdir(exist_ok=True)
    env = {
        'PATH': str(bin_dir), 'HOME': str(tmp / 'home'),
        'XDG_CONFIG_HOME': str(tmp / 'cfg'), 'XX_OS_HYPR_DIR': '/srv/hypr',
        'XX_WM_SYSTEMD_RUN_DIR': str(run_dir), 'CALLS': str(tmp / 'calls'),
    }
    env.update(extra)
    return env


def _calls(tmp: Path) -> list[str]:
    path = tmp / 'calls'
    return path.read_text().splitlines() if path.exists() else []


def _session(tmp: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(['/bin/sh', str(SESSION / 'xx-wm-hyprland-session')], env=env,
                          stdin=subprocess.PIPE, check=False, capture_output=True,
                          text=True, timeout=30)


CLEAN = ['systemctl --user stop xx-wm-hyprland-session.target',
         'systemctl --user unset-environment WAYLAND_DISPLAY DISPLAY HYPRLAND_INSTANCE_SIGNATURE']


class TestSession:
    def test_order_of_a_whole_session(self, tmp_path):
        out = _session(tmp_path, _env(tmp_path, _bin(tmp_path)))
        assert out.returncode == 0, out.stderr
        calls = [c for c in _calls(tmp_path) if not c.startswith('  ')]
        assert calls[:2] == CLEAN
        assert calls[2].startswith('Hyprland --config /srv/hypr/hyprland.lua stdin=')
        assert calls[3].startswith('dbus-update-activation-environment --systemd ')
        assert calls[4:] == [
            'systemctl --user --no-block start xx-wm-hyprland-session.target',
            'xx-wm ',
            'hyprctl dispatch hl.dsp.exit()',
            *CLEAN,
        ]

    def test_hyprland_keeps_the_session_stdin(self, tmp_path):
        _session(tmp_path, _env(tmp_path, _bin(tmp_path)))
        hypr = next(c for c in _calls(tmp_path) if c.startswith('Hyprland '))
        assert 'stdin=pipe:' in hypr, hypr

    def test_imports_what_is_set(self, tmp_path):
        env = _env(tmp_path, _bin(tmp_path), GSK_RENDERER='gl')
        out = _session(tmp_path, env)
        assert out.returncode == 0, out.stderr
        lines = _calls(tmp_path)
        start = next(i for i, c in enumerate(lines) if c.startswith('dbus-update'))
        names = lines[start].split()[2:]
        values = dict(ln.strip().split('=', 1) for ln in lines[start + 1:] if ln.startswith('  '))
        # QT_QPA_PLATFORMTHEME is set only where Qt's GTK plugin is installed.
        assert [n for n in names if n != 'QT_QPA_PLATFORMTHEME'] == ['WAYLAND_DISPLAY', 'HYPRLAND_INSTANCE_SIGNATURE', 'XDG_CURRENT_DESKTOP',
                         'XDG_SESSION_TYPE', 'XX_OS_HYPR_DIR', 'XX_WM_SESSION', 'GTK_THEME',
                         'ADWAITA_COLOR_SCHEME', 'GSK_RENDERER']
        assert values['WAYLAND_DISPLAY'] == 'wayland-7'
        assert values['HYPRLAND_INSTANCE_SIGNATURE'] == 'sig-7'
        assert values['XDG_CURRENT_DESKTOP'] == 'XX-WM:Hyprland'
        assert values['XX_OS_HYPR_DIR'] == '/srv/hypr'
        # DISPLAY is not set (no Xwayland here), so it is not passed on.
        assert 'DISPLAY' not in names

    def test_crashed_hyprland_still_cleans_up(self, tmp_path):
        out = _session(tmp_path, _env(tmp_path, _bin(tmp_path), FAKE_HYPR='crash'))
        assert out.returncode == 128 + signal.SIGKILL
        calls = _calls(tmp_path)
        # Started, then (no shell exit: Hyprland died) stopped.
        assert 'systemctl --user --no-block start xx-wm-hyprland-session.target' in calls
        assert calls[-2:] == CLEAN

    def test_term_from_the_greeter_reaches_hyprland(self, tmp_path):
        env = _env(tmp_path, _bin(tmp_path), FAKE_HYPR='wait')
        proc = subprocess.Popen(['/bin/sh', str(SESSION / 'xx-wm-hyprland-session')], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            ready = tmp_path / 'calls.ready'
            deadline = time.monotonic() + 20
            while not ready.exists():
                assert time.monotonic() < deadline, 'fake Hyprland never got going'
                assert proc.poll() is None, proc.communicate()
                time.sleep(0.05)
            proc.send_signal(signal.SIGTERM)
            _, err = proc.communicate(timeout=20)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        assert proc.returncode == 0, err
        calls = _calls(tmp_path)
        assert 'Hyprland got TERM' in calls
        assert calls[-2:] == CLEAN

    def test_without_dbus_tool_the_manager_still_gets_it(self, tmp_path):
        out = _session(tmp_path, _env(tmp_path, _bin(tmp_path, dbus=False)))
        assert out.returncode == 0, out.stderr
        imp = [c for c in _calls(tmp_path) if 'import-environment' in c]
        assert len(imp) == 1
        assert 'HYPRLAND_INSTANCE_SIGNATURE' in imp[0] and 'WAYLAND_DISPLAY' in imp[0]

    def test_no_systemd_no_calls(self, tmp_path):
        out = _session(tmp_path, _env(tmp_path, _bin(tmp_path), systemd=False))
        assert out.returncode == 0, out.stderr
        calls = _calls(tmp_path)
        assert not [c for c in calls if c.startswith(('systemctl', 'dbus-update'))]
        assert any(c.startswith('Hyprland ') for c in calls)
        assert 'xx-wm ' in calls

    def test_no_systemctl_on_path(self, tmp_path):
        out = _session(tmp_path, _env(tmp_path, _bin(tmp_path, systemctl=False)))
        assert out.returncode == 0, out.stderr
        assert not [c for c in _calls(tmp_path) if c.startswith('dbus-update')]


def _unit(path: Path) -> dict[str, list[str]]:
    keys: dict[str, list[str]] = {}
    for ln in path.read_text().splitlines():
        ln = ln.strip()
        if ln and not ln.startswith(('#', ';', '[')) and '=' in ln:
            k, v = ln.split('=', 1)
            keys.setdefault(k, []).extend(v.split())
    return keys


class TestTarget:
    def test_binds_the_graphical_session(self):
        unit = _unit(TARGET)
        assert unit['BindsTo'] == ['graphical-session.target']
        assert unit['After'] == ['graphical-session-pre.target']
        assert 'graphical-session-pre.target' in unit['Wants']
        assert 'RefuseManualStart' not in unit

    def test_session_services(self):
        wants = _unit(TARGET)['Wants']
        assert {'xx-dock.service', 'cliphist.service', 'xdg-user-dirs.service'} <= set(wants)
        # The shell's own (polkit agent, notifications, idle) start nowhere here.
        for other in ('hypridle', 'swaync', 'polkit', 'dunst'):
            assert not [w for w in wants if other in w]

    def test_xx_dock_starts_one_way_only(self):
        # Owner, 2026-12-09: the session target starts xx-dock by name, so
        # its unit has no [Install] section to enable as a second way.
        unit = (HYPR.parent / 'dock' / 'units' / 'xx-dock.service').read_text(encoding='utf-8')
        sections = [ln.strip() for ln in unit.splitlines() if ln.startswith('[')]
        assert sections == ['[Unit]', '[Service]']
        assert 'WantedBy' not in unit
        assert 'xx-dock.service' in _unit(TARGET)['Wants']

    def test_clipboard_history_survives_mode_switches(self):
        # Owner, 2026-12-09: cliphist runs in every mode. The session target
        # starts it; nothing desk-only may own it, or leaving desk mode
        # (xx-dock stopping xx-desk.target) would stop it.
        assert 'cliphist.service' in _unit(TARGET)['Wants']
        desk_owned = [HYPR.parent / 'desk', HYPR.parent / 'dock' / 'units',
                      HYPR.parent / 'dock' / 'config']
        for top in desk_owned:
            for path in sorted(top.rglob('*')):
                if path.is_file() and path.suffix in ('.service', '.target',
                                                      '.conf', '.toml'):
                    assert 'cliphist' not in path.read_text(encoding='utf-8'), path

    @pytest.mark.skipif(not Path('/usr/lib/systemd/user/graphical-session.target').exists(),
                        reason="no systemd's graphical-session.target here")
    def test_systemd_refuses_a_manual_start(self):
        # Why the target exists: systemd's own unit cannot be started by hand
        # and stops when unneeded.
        unit = _unit(Path('/usr/lib/systemd/user/graphical-session.target'))
        assert unit.get('RefuseManualStart') == ['yes']
        assert unit.get('StopWhenUnneeded') == ['yes']

    def test_install_ships_the_target(self, tmp_path):
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'DESTDIR': str(tmp_path),
               'HYPR_IPC_BIN': str(tmp_path / 'none')}
        out = subprocess.run(['/bin/sh', str(HYPR / 'install.sh')], env=env, check=False,
                             capture_output=True, text=True, timeout=20)
        assert out.returncode == 0, out.stderr
        shipped = tmp_path / 'usr/local/lib/systemd/user/xx-wm-hyprland-session.target'
        assert shipped.read_bytes() == TARGET.read_bytes()

    def test_starts_the_secret_service(self):
        # The login keyring (../keyring) is up before the first PIN unlock.
        assert 'oo7-daemon.service' in _unit(TARGET)['Wants']

    def test_session_and_init_name_the_same_target(self):
        for script in ('xx-wm-hyprland-session', 'xx-wm-hyprland-init'):
            assert TARGET.name in (SESSION / script).read_text()


KEYRING_DATA = HYPR.parent / 'keyring' / 'data'


def _install(tmp_path, **extra):
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'DESTDIR': str(tmp_path),
           'HYPR_IPC_BIN': str(tmp_path / 'none'),
           'KEYRING_BIN': str(tmp_path / 'none'), **extra}
    out = subprocess.run(['/bin/sh', str(HYPR / 'install.sh')], env=env, check=False,
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return out


class TestKeyringInstall:
    def test_activation_goes_through_systemd(self):
        unit = _unit(KEYRING_DATA / 'org.freedesktop.secrets.service')
        assert unit['Name'] == ['org.freedesktop.secrets']
        # Never a second daemon: the bus only asks systemd for the unit.
        assert unit['SystemdService'] == ['oo7-daemon.service']
        assert unit['Exec'] == ['/bin/false']

    def test_ships_helper_activation_and_drop_in(self, tmp_path):
        helper = tmp_path / 'built' / 'xx-keyring'
        helper.parent.mkdir()
        helper.write_text('#!/bin/sh\n')
        helper.chmod(0o755)
        out = _install(tmp_path, KEYRING_BIN=str(helper))
        assert 'xx-keyring' not in out.stderr
        assert os.access(tmp_path / 'usr/local/libexec/xx-keyring', os.X_OK)
        shipped = tmp_path / 'usr/local/share/dbus-1/services/org.freedesktop.secrets.service'
        assert shipped.read_bytes() == (KEYRING_DATA / shipped.name).read_bytes()
        drop_in = (tmp_path / 'usr/local/lib/systemd/user/oo7-daemon.service.d'
                   / 'xx-keyring.conf')
        unit = _unit(drop_in)
        assert unit['ExecStartPost'] == ['-/usr/local/libexec/xx-keyring', 'unlock', '--auto']
        assert '@' not in drop_in.read_text()

    def test_prefix_reaches_the_drop_in(self, tmp_path):
        helper = tmp_path / 'xx-keyring'
        helper.write_text('#!/bin/sh\n')
        helper.chmod(0o755)
        _install(tmp_path, KEYRING_BIN=str(helper), PREFIX='/usr')
        drop_in = tmp_path / 'usr/lib/systemd/user/oo7-daemon.service.d/xx-keyring.conf'
        assert _unit(drop_in)['ExecStartPost'][0] == '-/usr/libexec/xx-keyring'
        # keyring_client looks there.
        assert '/usr/libexec/xx-keyring' in (
            HYPR.parent / 'launcher' / 'src' / 'keyring_client.py').read_text()

    def test_without_the_helper_no_drop_in(self, tmp_path):
        out = _install(tmp_path)
        assert 'xx-keyring' in out.stderr
        assert not (tmp_path / 'usr/local/libexec/xx-keyring').exists()
        assert not (tmp_path / 'usr/local/lib/systemd/user/oo7-daemon.service.d').exists()
        # The activation file still ships: libsecret apps start oo7 through it.
        assert (tmp_path / 'usr/local/share/dbus-1/services'
                / 'org.freedesktop.secrets.service').is_file()
