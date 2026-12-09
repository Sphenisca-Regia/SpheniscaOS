# SPDX-License-Identifier: MPL-2.0
"""The Hyprland entry file, the handset profile and the session script, run
against stand-ins: Lua 5.5 (Hyprland 0.57's Lua) with a recording `hl`
table (hypr_stub.lua), and a fake `Hyprland` on a minimal PATH. Nothing
here talks to a compositor."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

XXWM = Path(__file__).parent.parent
HYPR = XXWM / 'hypr'
STUB = Path(__file__).parent / 'hypr_stub.lua'
LUA = shutil.which('lua5.5') or shutil.which('lua')


def _lua_is_55() -> bool:
    if not LUA:
        return False
    out = subprocess.run([LUA, '-v'], check=False, capture_output=True,
                         text=True, timeout=10)
    return 'Lua 5.5' in (out.stdout + out.stderr)


needs_lua = pytest.mark.skipif(not _lua_is_55(), reason='needs Lua 5.5')


def _env(tmp: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ('HYPRLAND_INSTANCE_SIGNATURE', 'WAYLAND_DISPLAY')}
    env.update({
        'HOME': str(tmp / 'home'),
        'XDG_CONFIG_HOME': str(tmp / 'cfg'),
        'XDG_RUNTIME_DIR': str(tmp / 'run'),
        'XX_OS_HYPR_DIR': str(HYPR),
        'XX_WM_PHOC_INI': str(tmp / 'none.ini'),
    })
    env.update(extra)
    for d in ('home', 'cfg', 'run'):
        (tmp / d).mkdir(exist_ok=True)
    return env


def _run(env: dict[str, str], entry: Path = HYPR / 'hyprland.lua') -> list[str]:
    assert LUA is not None
    out = subprocess.run([LUA, str(STUB), str(entry)], env=env,
                         check=False, capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return out.stdout.splitlines()


def _calls(lines: list[str], name: str) -> list[str]:
    return [ln for ln in lines if ln.startswith(f'CALL {name} ')]


def _link_active(tmp: Path, target: Path) -> None:
    d = tmp / 'cfg' / 'hypr' / 'xx'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'active').symlink_to(target)


def _write_mode(tmp: Path, text: str) -> None:
    d = tmp / 'run' / 'xx-dock'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'mode').write_text(text, encoding='utf-8')


def _root_with_desk_binds(tmp: Path, binds: str | None) -> Path:
    """A profile root holding the real handset profile and, optionally, a
    desk binds file."""
    root = tmp / 'root'
    root.mkdir()
    (root / 'handset').symlink_to(HYPR / 'handset')
    (root / 'hyprland.lua').symlink_to(HYPR / 'hyprland.lua')
    if binds is not None:
        (root / 'desk').mkdir()
        (root / 'desk' / 'keybinds.lua').write_text(binds, encoding='utf-8')
    return root


@needs_lua
class TestEntryFile:
    def test_no_link_falls_back_to_handset(self, tmp_path):
        lines = _run(_env(tmp_path))
        assert any('loading the handset profile' in ln for ln in lines)
        assert any('"xx-handset-app"' in ln for ln in _calls(lines, 'window_rule'))

    def test_link_selects_the_profile(self, tmp_path):
        desk = tmp_path / 'desk'
        desk.mkdir()
        (desk / 'init.lua').write_text('hl.config({ desk_marker = true })\n')
        _link_active(tmp_path, desk)
        lines = _run(_env(tmp_path))
        assert any('desk_marker=true' in ln for ln in _calls(lines, 'config'))
        assert not _calls(lines, 'window_rule')

    def test_link_to_handset(self, tmp_path):
        _link_active(tmp_path, HYPR / 'handset')
        lines = _run(_env(tmp_path))
        assert not any(ln.startswith('LOG ') for ln in lines)
        assert _calls(lines, 'window_rule')

    def test_shell_starts_once_from_libexec(self, tmp_path):
        lines = _run(_env(tmp_path, XX_STUB_FIRE_START='1',
                          XX_WM_LIBEXEC='/opt/x/libexec'))
        assert _calls(lines, 'on')[0].startswith('CALL on "hyprland.start"')
        assert _calls(lines, 'exec_cmd') == [
            'CALL exec_cmd "/opt/x/libexec/xx-wm-hyprland-init"']


@needs_lua
class TestHandsetProfile:
    def test_rules(self, tmp_path):
        lines = _run(_env(tmp_path))
        rules = _calls(lines, 'window_rule')
        app, dialog, pip = rules
        assert 'workspace="empty"' in app and 'maximize=true' in app
        assert 'modal=false' in app and 'negative:' in app
        assert 'match={modal=true}' in dialog
        assert 'float=true' in dialog and 'center=true' in dialog
        assert 'maximize=false' in dialog
        assert 'pin=true' in pip and 'float=true' in pip
        layer = _calls(lines, 'layer_rule')
        assert len(layer) == 1 and 'osk' in layer[0] and 'xx-wm-' in layer[0]

    def test_workspace_switch_fades(self, tmp_path):
        lines = _run(_env(tmp_path))
        ws = [ln for ln in _calls(lines, 'animation') if 'leaf="workspaces"' in ln]
        assert ws and 'style="fade"' in ws[0]

    def test_lock_restore_and_shell_owned_dpms(self, tmp_path):
        cfg = _calls(_run(_env(tmp_path)), 'config')[0]
        assert 'allow_session_lock_restore=true' in cfg
        assert 'key_press_enables_dpms=false' in cfg
        assert 'mouse_move_enables_dpms=false' in cfg

    def test_phoc_ini_scales(self, tmp_path):
        ini = tmp_path / 'phoc.ini'
        ini.write_text('[core]\nxwayland = false\nscale = 9\n'
                       '[output:DSI-1]\n# note\nscale = 2.5\n'
                       '[output:HDMI-A-1]\nscale=1\n')
        lines = _run(_env(tmp_path, XX_WM_PHOC_INI=str(ini)))
        mons = _calls(lines, 'monitor')
        assert 'output=""' in mons[0]
        assert 'output="DSI-1"' in mons[1] and 'scale="2.5"' in mons[1]
        assert 'output="HDMI-A-1"' in mons[2] and 'scale="1"' in mons[2]
        assert len(mons) == 3

    def test_keymap_from_session_env(self, tmp_path):
        lines = _run(_env(tmp_path, XKB_DEFAULT_LAYOUT='de',
                          XKB_DEFAULT_VARIANT='nodeadkeys'))
        inp = [ln for ln in _calls(lines, 'config') if 'kb_layout' in ln][0]
        assert 'kb_layout="de"' in inp and 'kb_variant="nodeadkeys"' in inp
        assert 'workspace_swipe_touch=false' in inp

    def test_handset_mode_has_no_binds(self, tmp_path):
        _write_mode(tmp_path, 'handset\n')
        assert not _calls(_run(_env(tmp_path)), 'bind')


@needs_lua
class TestKeyboardMode:
    def test_feeds_the_desk_binds(self, tmp_path):
        root = _root_with_desk_binds(
            tmp_path, 'hl.bind("SUPER + T", hl.dsp.exec_cmd("kitty"))\n')
        _write_mode(tmp_path, 'keyboard\n')
        lines = _run(_env(tmp_path, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')
        assert [ln for ln in _calls(lines, 'bind')] == [
            'CALL bind "SUPER + T" {arg="kitty",name="dsp.exec_cmd"}']

    def test_json_mode_file(self, tmp_path):
        root = _root_with_desk_binds(tmp_path, 'hl.bind("SUPER + T", nil)\n')
        _write_mode(tmp_path, '{"mode": "keyboard", "since": 3}')
        lines = _run(_env(tmp_path, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')
        assert len(_calls(lines, 'bind')) == 1

    def test_fallback_binds_without_desk(self, tmp_path):
        root = _root_with_desk_binds(tmp_path, None)
        _write_mode(tmp_path, 'keyboard')
        lines = _run(_env(tmp_path, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')
        binds = _calls(lines, 'bind')
        assert binds[0].startswith('CALL bind "SUPER + Q"')
        assert any(b.startswith('CALL bind "SUPER + 0"') for b in binds)
        assert 'CALL dsp.focus {workspace=10}' in lines

    def test_fallback_when_desk_binds_fail(self, tmp_path):
        root = _root_with_desk_binds(tmp_path, 'error("broken")\n')
        _write_mode(tmp_path, 'keyboard')
        lines = _run(_env(tmp_path, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')
        assert any('broken' in ln for ln in lines if ln.startswith('LOG '))
        assert _calls(lines, 'bind')[0].startswith('CALL bind "SUPER + Q"')

    @pytest.mark.parametrize('text', ['', 'KEYBOARD', 'keyboard desk', '\x00\xff', 'x' * 9000])
    def test_unknown_mode_is_handset(self, tmp_path, text):
        root = _root_with_desk_binds(tmp_path, 'hl.bind("SUPER + T", nil)\n')
        _write_mode(tmp_path, text)
        lines = _run(_env(tmp_path, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')
        assert not _calls(lines, 'bind')


class TestSessionScript:
    """The session script with a fake Hyprland on a PATH that holds only
    what the script needs (no gsettings: the host's settings stay alone)."""

    def _session(self, tmp: Path) -> tuple[subprocess.CompletedProcess, Path]:
        bin_dir = tmp / 'bin'
        bin_dir.mkdir()
        for tool in ('python3', 'mkdir', 'chmod', 'mv', 'ln', 'dirname', 'cat'):
            path = shutil.which(tool)
            assert path, tool
            (bin_dir / tool).symlink_to(path)
        args = tmp / 'hyprland-args'
        fake = bin_dir / 'Hyprland'
        fake.write_text(f'#!/bin/sh\necho "$@" >"{args}"\necho "$XX_WM_LIBEXEC" >>"{args}"\n')
        fake.chmod(0o755)
        env = {
            'PATH': str(bin_dir), 'HOME': str(tmp / 'home'),
            'XDG_CONFIG_HOME': str(tmp / 'cfg'), 'XX_OS_HYPR_DIR': '/srv/hypr',
            'GSETTINGS_BACKEND': 'memory',
        }
        (tmp / 'home').mkdir(exist_ok=True)
        out = subprocess.run(['/bin/sh', str(HYPR / 'session' / 'xx-wm-hyprland-session')],
                             env=env, check=False, capture_output=True, text=True, timeout=20)
        return out, args

    def test_links_handset_and_starts_hyprland(self, tmp_path):
        out, args = self._session(tmp_path)
        assert out.returncode == 0, out.stderr
        link = tmp_path / 'cfg' / 'hypr' / 'xx' / 'active'
        assert os.readlink(link) == '/srv/hypr/handset'
        first, libexec = args.read_text().splitlines()
        assert first == '--config /srv/hypr/hyprland.lua'
        assert libexec == str(HYPR / 'session')

    def test_resets_a_desk_link(self, tmp_path):
        link_dir = tmp_path / 'cfg' / 'hypr' / 'xx'
        link_dir.mkdir(parents=True)
        (link_dir / 'active').symlink_to('/srv/hypr/desk')
        out, _ = self._session(tmp_path)
        assert out.returncode == 0, out.stderr
        assert os.readlink(link_dir / 'active') == '/srv/hypr/handset'

    def test_leaves_a_real_directory(self, tmp_path):
        own = tmp_path / 'cfg' / 'hypr' / 'xx' / 'active'
        own.mkdir(parents=True)
        out, _ = self._session(tmp_path)
        assert out.returncode == 0, out.stderr
        assert own.is_dir() and not own.is_symlink()
        assert 'not a link' in out.stderr


def test_install_stages_the_layout(tmp_path):
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'DESTDIR': str(tmp_path),
           'HYPR_IPC_BIN': str(tmp_path / 'none')}
    out = subprocess.run(['/bin/sh', str(HYPR / 'install.sh')], env=env,
                         check=False, capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    root = tmp_path / 'usr/share/xx-os/hypr'
    assert (root / 'hyprland.lua').is_file()
    assert sorted(p.name for p in (root / 'handset').iterdir()) == sorted(
        p.name for p in (HYPR / 'handset').glob('*.lua'))
    libexec = tmp_path / 'usr/local/libexec'
    for name in ('xx-wm-hyprland-session', 'xx-wm-hyprland-init'):
        assert os.access(libexec / name, os.X_OK)
    desktop = (tmp_path / 'usr/share/wayland-sessions/xx-wm-hyprland.desktop').read_text()
    assert 'Exec=/usr/local/libexec/xx-wm-hyprland-session\n' in desktop
    assert 'xx-hypr-ipc' in out.stderr
