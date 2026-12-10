# SPDX-License-Identifier: MPL-2.0
"""desk/keybinds.lua: the desk binds, used by the desk profile and fed into
the handset profile in keyboard mode (C1). Run under Lua 5.5 against the
recording `hl` stand-in (hypr_stub.lua), with a small piercing-dots
keybinds.lua of the same shape as the real one; the real one too when
XX_PIERCING_DOTS points at a piercing-dots checkout. The PKGBUILD's
prepare() is run on fake sources to show the package ships the file."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test_hypr_profile import HYPR, LUA, STUB, _calls, _env, _link_active, _write_mode, needs_lua

XXWM = HYPR.parent
DESK = XXWM / 'desk'
PKGBUILD = XXWM.parent / 'packaging' / 'xx-desk-piercing' / 'PKGBUILD'
# piercing-dots' notify daemons (resources/.scripts/Control-Scripts/) that
# start with the desk, one unit each.
NOTIFY_SCRIPTS = ('battery-notify.sh', 'bluetooth-notify.sh', 'network-notify.sh',
                  'workspace-notify.sh')

# The shape of piercing-dots' keybinds.lua: locals for the modifiers, the
# binds the phone changes, one it drops in keyboard mode, the two touch keys
# (bbe62c7) it drops in both modes, gestures.
PIERCING_BINDS = '''\
local mainMod = "SUPER"
local ctrlMod = "CTRL"
hl.bind(mainMod .. " + Q", hl.dsp.window.close())
hl.bind(mainMod .. " + C", hl.dsp.exec_cmd([[waterfox || flatpak run net.waterfox.waterfox]]))
hl.bind(mainMod .. " + R", hl.dsp.exec_cmd([[bash ~/.scripts/Control-Scripts/toggle-topbar.sh]]))
hl.bind(mainMod .. " + T", hl.dsp.exec_cmd([[kitty tmux]]))
hl.bind(ctrlMod .. " + ALT + Delete", hl.dsp.exec_cmd([[kitty flatpak run io.missioncenter.MissionCenter]]))
hl.bind(ctrlMod .. " + ALT + SHIFT + K", hl.dsp.exec_cmd([[sudo shutdown -h now]]))
hl.bind(mainMod .. " + grave", hl.dsp.exec_cmd([[hyprlock]]))
hl.bind(mainMod .. " + SHIFT + grave", hl.dsp.exec_cmd([[systemctl suspend]]), { locked = true })
hl.bind(ctrlMod .. " + SHIFT + ALT + Delete", hl.dsp.exec_cmd([[systemctl poweroff]]))
hl.bind("XF86AudioMute", hl.dsp.exec_cmd([[~/.scripts/Control-Scripts/volume.sh mute]]), { locked = true })
hl.bind("XF86RotationLockToggle", hl.dsp.exec_cmd([[bash ~/.scripts/Control-Scripts/touch-gestures.sh rotation-lock]]))
hl.bind("XF86ScreenSaver", hl.dsp.exec_cmd([[bash ~/.scripts/Control-Scripts/touch-gestures.sh keyboard]]))
for workspace = 1, 10 do
    hl.bind(mainMod .. " + " .. workspace % 10, hl.dsp.focus({ workspace = tostring(workspace) }))
end
hl.gesture({ fingers = 3, direction = "horizontal", action = "workspace" })
hl.gesture({ fingers = 3, direction = "up", action = function() hl.exec_cmd("fuzzel") end })
hl.gesture({ fingers = 4, direction = "down", action = "close" })
'''

# piercing-dots' touch keys: touch-gestures.sh is not started on the desk.
TOUCH_KEYS = ('XF86RotationLockToggle', 'XF86ScreenSaver')

BIND = re.compile(r'^CALL bind "([^"]*)" (.*)$')


def _norm(keys: str) -> str:
    parts = [p.strip() for p in keys.split('+')]
    return '+'.join(sorted(p.upper() for p in parts[:-1]) + [parts[-1]])


def _binds(lines: list[str]) -> dict[str, str]:
    """Bound keys (normalised) to the rest of the call line; a key bound
    twice fails the test."""
    out: dict[str, str] = {}
    for ln in lines:
        m = BIND.match(ln)
        if m:
            key = _norm(m.group(1))
            assert key not in out, f'{m.group(1)} bound twice'
            out[key] = m.group(2)
    return out


def _dispatchers(lines: list[str]) -> str:
    """What the bound keys run, one bind line each."""
    return '\n'.join(ln for ln in lines if ln.startswith('CALL bind '))


def _desk_tree(tmp: Path, piercing: str | None = PIERCING_BINDS) -> Path:
    """An installed desk profile: this directory's Lua files and a
    piercing-dots/hyprland/ holding `piercing` as keybinds.lua (none when
    None) and empty stand-ins for its other modules."""
    desk = tmp / 'root' / 'desk'
    pd = desk / 'piercing-dots' / 'hyprland'
    pd.mkdir(parents=True)
    for f in ('init.lua', 'overlay.lua', 'keybinds.lua'):
        shutil.copy(DESK / f, desk / f)
    (pd / 'host.lua').write_text('return { use = function() end }\n')
    for m in ('env', 'general', 'rules', 'hypr-dynamic-cursor'):
        (pd / f'{m}.lua').write_text(f'hl.config({{ pd_{m.replace("-", "_")} = true }})\n')
    if piercing is not None:
        (pd / 'keybinds.lua').write_text(piercing)
    root = tmp / 'root'
    (root / 'handset').symlink_to(HYPR / 'handset')
    (root / 'hyprland.lua').symlink_to(HYPR / 'hyprland.lua')
    return root


def _run(env: dict[str, str], entry: Path) -> list[str]:
    assert LUA is not None
    out = subprocess.run([LUA, str(STUB), str(entry)], env=env, check=False,
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return out.stdout.splitlines()


def _bind_logs(lines: list[str]) -> list[str]:
    """Log lines about the binds: a skipped call or a failed load."""
    return [ln for ln in lines if ln.startswith('LOG ') and ('bind' in ln or 'keyboard' in ln)]


def _keyboard_mode(tmp: Path, root: Path) -> list[str]:
    _write_mode(tmp, 'keyboard\n')
    return _run(_env(tmp, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')


@needs_lua
class TestKeyboardMode:
    def test_loads_the_desk_binds(self, tmp_path):
        root = _desk_tree(tmp_path)
        lines = _keyboard_mode(tmp_path, root)
        binds = _binds(lines)
        # piercing-dots' binds, with the phone's changes in their place.
        assert binds['SUPER+T'] and binds['SUPER+0']
        assert not _bind_logs(lines), _bind_logs(lines)
        dsp = _dispatchers(lines)
        assert 'chromium' in dsp and 'notify-send -a xx-desk' in dsp
        assert 'loginctl lock-session' in dsp
        assert 'PowerOff b false' in dsp and 'Suspend b false' in dsp
        assert 'hyprlock' not in dsp and 'sudo' not in dsp
        assert 'locked=true' in binds['SHIFT+SUPER+grave']
        # No desk bar to toggle in keyboard mode.
        assert 'SUPER+R' not in binds
        assert 'xx-desk-waybar' not in dsp
        # No touch-gestures.sh keys: the shell owns touch and the keyboard.
        assert not set(TOUCH_KEYS) & set(binds)
        assert 'touch-gestures' not in dsp
        assert binds['XF86AudioMute']

    def test_one_three_finger_swipe(self, tmp_path):
        lines = _keyboard_mode(tmp_path, _desk_tree(tmp_path))
        gestures = _calls(lines, 'gesture')
        # The handset profile's swipe, then piercing-dots' other two.
        assert len(gestures) == 3, gestures
        assert sum('direction="horizontal"' in g for g in gestures) == 1
        assert any('direction="up"' in g and 'action=fn' in g for g in gestures)

    def test_only_bind_and_gesture(self, tmp_path):
        root = _desk_tree(tmp_path, PIERCING_BINDS + 'hl.config({ evil = true })\nhl.unbind("SUPER + Q")\n')
        lines = _run(_env(tmp_path), root / 'desk' / 'keybinds.lua')
        names = {ln.split()[1] for ln in lines if ln.startswith('CALL ')}
        assert names - {'bind', 'gesture'} <= {n for n in names if n.startswith('dsp.')}, names
        skipped = [ln for ln in lines if ln.startswith('LOG ')]
        assert any('skipped hl.config' in ln for ln in skipped)
        assert any('skipped hl.unbind' in ln for ln in skipped)

    def test_no_piercing_binds_falls_back(self, tmp_path):
        root = _desk_tree(tmp_path, piercing=None)
        lines = _keyboard_mode(tmp_path, root)
        assert any('desk binds' in ln for ln in lines if ln.startswith('LOG '))
        binds = _binds(lines)
        # The handset's minimal set, and nothing from the desk file.
        assert set(binds) >= {'SUPER+Q', 'SHIFT+SUPER+F', 'SUPER+0'}
        assert 'SUPER+C' not in binds

    def test_broken_piercing_binds_bind_nothing_of_theirs(self, tmp_path):
        root = _desk_tree(tmp_path, 'hl.bind("SUPER + T", hl.dsp.exec_cmd("kitty"))\nerror("half way")\n')
        lines = _keyboard_mode(tmp_path, root)
        assert any('half way' in ln for ln in lines if ln.startswith('LOG '))
        assert 'SUPER+T' not in _binds(lines)

    @pytest.mark.skipif(not os.environ.get('XX_PIERCING_DOTS'),
                        reason='set XX_PIERCING_DOTS to a piercing-dots checkout')
    def test_real_piercing_dots(self, tmp_path):
        real = Path(os.environ['XX_PIERCING_DOTS']) / 'dots/hypr/hyprland/keybinds.lua'
        root = _desk_tree(tmp_path, real.read_text())
        lines = _keyboard_mode(tmp_path, root)
        assert not _bind_logs(lines), _bind_logs(lines)
        binds = _binds(lines)
        assert len(binds) > 50 and 'SUPER+R' not in binds
        assert 'hyprlock' not in _dispatchers(lines)
        assert not set(TOUCH_KEYS) & set(binds)
        assert 'touch-gestures' not in _dispatchers(lines)


@needs_lua
class TestDeskMode:
    def test_desk_profile_uses_the_same_binds(self, tmp_path):
        root = _desk_tree(tmp_path)
        _link_active(tmp_path, root / 'desk')
        lines = _run(_env(tmp_path, XX_OS_HYPR_DIR=str(root)), root / 'hyprland.lua')
        binds = _binds(lines)
        assert not _calls(lines, 'unbind')
        assert 'xx-desk-waybar.service' in binds['SUPER+R'] or \
            'xx-desk-waybar.service' in _dispatchers(lines)
        assert 'chromium' in _dispatchers(lines)
        assert not set(TOUCH_KEYS) & set(binds)
        assert 'touch-gestures' not in _dispatchers(lines)
        assert len(_calls(lines, 'gesture')) == 3
        # The rest of the profile still loads: piercing-dots' modules, overlay.
        configs = '\n'.join(_calls(lines, 'config'))
        assert 'pd_general=true' in configs and 'allow_session_lock_restore=true' in configs
        assert not any(ln.startswith('LOG ') for ln in lines), lines


@pytest.mark.skipif(shutil.which('bash') is None, reason='needs bash')
class TestPackage:
    @staticmethod
    def _run(tmp_path, steps):
        """Fake sources under tmp_path/src, then the PKGBUILD's steps."""
        src = tmp_path / 'src'
        pd = src / 'piercing-dots'
        (pd / 'dots/hypr/hyprland').mkdir(parents=True)
        (pd / 'dots/hypr/hyprland/keybinds.lua').write_text(PIERCING_BINDS)
        # bbe62c7: execs.lua starts touch-gestures.sh, hyprland.lua loads an
        # optional ~/.config/hypr/local.lua last.
        (pd / 'dots/hypr/hyprland/execs.lua').write_text(
            'hl.exec_cmd([[bash ~/.scripts/Control-Scripts/touch-gestures.sh]])\n')
        (pd / 'dots/hypr/hyprland.lua').write_text(
            'require("hyprland/execs")\nlocal ok, err = pcall(require, "local")\n')
        (pd / 'LICENSE').write_text('MIT\n')
        menu = pd / 'resources/.scripts/PiercingXX-Settings-Menu'
        menu.mkdir(parents=True)
        for f in ('update-system.sh', 'terminal-software-manager.sh', 'update-piercingXX.sh',
                  'update-mirrors.sh', 'clean-system.sh', 'settings-menu.sh'):
            (menu / f).write_text('#!/bin/sh\n')
        control = pd / 'resources/.scripts/Control-Scripts'
        control.mkdir(parents=True)
        for f in NOTIFY_SCRIPTS + ('update-notify.sh', 'touch-gestures.sh', 'start-session.sh'):
            (control / f).write_text('#!/bin/bash\n')
        (src / 'SpheniscaOS').symlink_to(XXWM.parent)
        pkg = tmp_path / 'pkg'
        script = f'set -e; source "{PKGBUILD}"; srcdir="{src}"; pkgdir="{pkg}"; {steps}'
        out = subprocess.run(['bash', '-c', script], check=False, capture_output=True,
                             text=True, timeout=60, env={'PATH': os.environ['PATH']})
        assert out.returncode == 0, out.stderr
        return src, pkg

    def test_package_ships_every_desk_unit(self, tmp_path):
        _, pkg = self._run(tmp_path, 'prepare; package')
        unitdir = pkg / 'usr/lib/systemd/user'
        units = sorted(p.name for p in (DESK / 'units').glob('*.service'))
        assert sorted(p.name for p in unitdir.glob('*.service')) == units
        wants = unitdir / 'xx-desk.target.wants'
        assert sorted(p.name for p in wants.iterdir()) == units
        for name in units:
            assert os.readlink(wants / name) == f'../{name}'
            text = (unitdir / name).read_text()
            assert 'PartOf=xx-desk.target' in text, name
            assert 'WantedBy=xx-desk.target' in text, name
            assert 'StartLimitBurst=' in text and 'Restart=on-failure' in text, name
            # A script the unit runs from the package is in the package.
            for arg in re.findall(r'^ExecStart=(.*)$', text, re.M)[0].split():
                if arg.startswith('/usr/share/xx-os/'):
                    assert (pkg / arg.lstrip('/')).is_file(), (name, arg)

    def test_notify_scripts_start_with_the_desk(self, tmp_path):
        # Owner, 2026-12-09: piercing-dots' notify daemons run as desk units,
        # except update-notify.sh (see the desk README).
        started = {}
        for unit in (DESK / 'units').glob('*.service'):
            m = re.search(r'^ExecStart=/usr/bin/bash /usr/share/xx-os/hypr/desk/scripts/'
                          r'Control-Scripts/(\S+)$', unit.read_text(), re.M)
            if m:
                started[m.group(1)] = unit.name
        assert sorted(started) == sorted(NOTIFY_SCRIPTS)
        assert all(u == f'xx-desk-{s[:-3]}.service' for s, u in started.items())
        for unit in (DESK / 'units').glob('*.service'):
            assert 'update-notify' not in unit.read_text()

    def test_prepare_ships_keybinds(self, tmp_path):
        src, _ = self._run(tmp_path, 'prepare')
        desk = src / 'desk'
        assert (desk / 'keybinds.lua').read_bytes() == (DESK / 'keybinds.lua').read_bytes()
        # The path rewrite reached the copied piercing-dots binds.
        copied = (desk / 'piercing-dots/hyprland/keybinds.lua').read_text()
        assert '~/.scripts/' not in copied
        assert '/usr/share/xx-os/hypr/desk/scripts/Control-Scripts/toggle-topbar.sh' in copied
        if LUA:
            # Keyboard mode loads the prepared file.
            root = tmp_path / 'root'
            root.mkdir()
            (root / 'handset').symlink_to(HYPR / 'handset')
            (root / 'hyprland.lua').symlink_to(HYPR / 'hyprland.lua')
            (root / 'desk').symlink_to(desk)
            lines = _keyboard_mode(tmp_path, root)
            assert 'SUPER+T' in _binds(lines)
            assert 'chromium' in _dispatchers(lines)

    def test_touch_gestures_and_local_lua_stay_out(self, tmp_path):
        # Owner, 2026-12-09: piercing-dots starts touch-gestures.sh from
        # execs.lua and loads ~/.config/hypr/local.lua from hyprland.lua.
        # The desk loads neither file, and no unit starts the script.
        _, pkg = self._run(tmp_path, 'prepare; package')
        dest = pkg / 'usr/share/xx-os/hypr/desk'
        assert not (dest / 'piercing-dots/hyprland.lua').exists()
        assert (dest / 'piercing-dots/hyprland/execs.lua').is_file()
        assert (dest / 'scripts/Control-Scripts/touch-gestures.sh').is_file()
        for f in ('init.lua', 'overlay.lua', 'keybinds.lua'):
            text = (DESK / f).read_text()
            code = '\n'.join(ln for ln in text.splitlines()
                             if not ln.lstrip().startswith('--'))
            assert 'execs' not in code and 'local.lua' not in code, f
            assert not re.search(r'require\W+local\b', code), f
        for unit in (pkg / 'usr/lib/systemd/user').glob('*.service'):
            assert 'touch-gestures' not in unit.read_text(), unit.name
