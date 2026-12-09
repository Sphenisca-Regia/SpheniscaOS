# SPDX-License-Identifier: MPL-2.0
"""One shell per session (1.3) and session naming (1.6).

Every session starts the shell directly (xx-wm-session under phoc,
xx-wm-river-init, xx-wm-hyprland-init). The old systemd user unit
xx-wm.service could start a second shell beside the session's own, so it
is retired: not shipped, never enabled, and disabled and deleted by the
installer on hosts that still have it.
The OpenRC init script must use the meson-configured libexec path.
"""
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
INSTALL_SH = REPO / 'scripts' / 'install.sh'
OPENRC = REPO / 'launcher' / 'data' / 'openrc' / 'xx-wm'
MESON_BUILD = REPO / 'launcher' / 'meson.build'
RETIRED_UNIT = REPO / 'launcher' / 'data' / 'systemd' / 'xx-wm.service'
DESKTOP = REPO / 'launcher' / 'data' / 'xx-wm.desktop.in'


@pytest.fixture(scope='module')
def install_script():
    assert INSTALL_SH.is_file(), f'missing {INSTALL_SH}'
    return INSTALL_SH.read_text()


def _function_body(script, name):
    start = script.find(name + '() {')
    assert start != -1, f'{name} not defined'
    depth = 0
    for i in range(start, len(script)):
        if script[i] == '{':
            depth += 1
        elif script[i] == '}':
            depth -= 1
            if depth == 0 and script[i - 1] == '\n':
                return script[start:i]
    return ''


def test_enable_service_never_enables_the_shell_unit(install_script):
    body = _function_body(install_script, 'enable_service')
    assert 'enable xx-wm\n' not in body
    assert 'enable xx-wm ' not in body
    assert 'enable --now xx-wm' not in body
    assert 'systemctl --user start xx-wm' not in body
    assert 'retire_user_unit' in body


def test_retire_user_unit_disables_without_stopping(install_script):
    body = _function_body(install_script, 'retire_user_unit')
    # Not --now: the unit may be the shell this install runs under.
    assert 'systemctl --user disable xx-wm.service' in body
    assert '--now' not in body
    assert 'rm -f "$_ru_file"' in body
    assert '/usr/share/systemd/user/xx-wm.service' in body


def test_shell_unit_is_not_shipped():
    assert not RETIRED_UNIT.exists()
    meson = MESON_BUILD.read_text(encoding='utf-8')
    assert "'data/systemd/xx-wm.service'" not in meson


def test_openrc_uses_configured_libexec():
    text = OPENRC.read_text()
    assert '@libexecdir@/xx-wm-session' in text
    assert '/usr/libexec/xx-wm-session' not in text


def test_openrc_uses_meson_libexecdir():
    text = OPENRC.read_text(encoding='utf-8')
    assert '@libexecdir@/xx-wm-session' in text
    assert '/usr/libexec/xx-wm-session' not in text
    meson = MESON_BUILD.read_text(encoding='utf-8')
    assert "input: 'data/openrc/xx-wm'" in meson
    assert 'configure_file' in meson


def test_meson_configures_openrc():
    text = MESON_BUILD.read_text()
    assert 'data/openrc/xx-wm' in text
    assert 'configure_file' in text


def test_names_xx_wm_session(install_script):
    assert 'PiercingOS' not in install_script
    assert 'Select the XX-WM session' in install_script


def test_installer_names_the_xx_wm_session(install_script):
    assert 'PiercingOS' not in install_script
    assert 'Select the XX-WM session' in install_script


def test_session_file_is_named_xx_wm():
    desktop = DESKTOP.read_text(encoding='utf-8')
    assert 'Name=XX-WM' in desktop


def test_script_syntax_parses(install_script):
    result = subprocess.run(
        ['sh', '-n', str(INSTALL_SH)], capture_output=True, text=True,
        check=False)
    assert result.returncode == 0, result.stderr


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
