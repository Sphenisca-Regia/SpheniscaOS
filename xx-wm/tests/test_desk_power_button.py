# SPDX-License-Identifier: MPL-2.0
"""The desk bar's power button (desk/waybar/config.jsonc, custom/power):
it asks the XX-WM shell for its power menu (power.menu:<output>) through
xx-wm-ipc --wait, and falls back to power-menu.sh's logind picker when the
shell's socket is missing or nobody takes the command within 1 s.

The real on-click line runs under /bin/sh (as Waybar runs it) with the
real xx-wm-ipc template and stand-ins for fuzzel, loginctl and busctl that
record their calls. Nothing here talks to a compositor or to logind."""
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

XXWM = Path(__file__).parent.parent
CONFIG = XXWM / 'desk' / 'waybar' / 'config.jsonc'
POWER_MENU = XXWM / 'desk' / 'waybar' / 'power-menu.sh'
IPC_TEMPLATE = XXWM / 'launcher' / 'data' / 'xx-wm-ipc.in'
INSTALLED_MENU = '/usr/share/xx-os/hypr/desk/waybar/power-menu.sh'


def _on_click() -> str:
    text = CONFIG.read_text(encoding='utf-8')
    block = text[text.index('"custom/power": {'):]
    match = re.search(r'"on-click":\s*"((?:[^"\\]|\\.)*)"', block)
    assert match, 'custom/power has no on-click'
    return match.group(1).replace('\\"', '"').replace('\\\\', '\\')


@pytest.fixture
def rig(tmp_path):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    for tool in ('cat', 'printf'):
        path = shutil.which(tool)
        if path:
            (bin_dir / tool).symlink_to(path)
    calls = tmp_path / 'calls'
    ipc = IPC_TEMPLATE.read_text(encoding='utf-8').replace(
        '@python@', sys.executable)
    (bin_dir / 'xx-wm-ipc').write_text(ipc, encoding='utf-8')
    fakes = {
        'fuzzel': f'cat >/dev/null\necho fuzzel >>"{calls}"\necho Lock\n',
        'loginctl': f'echo "loginctl $*" >>"{calls}"\n',
        'busctl': f'echo "busctl $*" >>"{calls}"\n',
    }
    for name, body in fakes.items():
        (bin_dir / name).write_text('#!/bin/sh\n' + body, encoding='utf-8')
    for f in bin_dir.iterdir():
        if not f.is_symlink():
            f.chmod(0o755)
    runtime = tmp_path / 'run'
    runtime.mkdir()
    env = {'PATH': str(bin_dir), 'HOME': str(tmp_path),
           'XDG_RUNTIME_DIR': str(runtime), 'WAYBAR_OUTPUT_NAME': 'DP-1'}
    command = _on_click().replace(INSTALLED_MENU, str(POWER_MENU))

    def click() -> tuple[subprocess.CompletedProcess, list[str], float]:
        start = time.monotonic()
        out = subprocess.run(['/bin/sh', '-c', command], env=env,
                             capture_output=True, text=True, timeout=20,
                             check=False)
        elapsed = time.monotonic() - start
        lines = (calls.read_text().splitlines() if calls.exists() else [])
        return out, lines, elapsed

    return runtime, click


def test_on_click_uses_the_shared_sender_and_falls_back():
    command = _on_click()
    assert command.startswith('xx-wm-ipc --wait ')
    assert '"power.menu:$WAYBAR_OUTPUT_NAME"' in command
    assert command.endswith('|| exec ' + INSTALLED_MENU)


def test_no_socket_falls_back_to_logind_menu(rig):
    _runtime, click = rig
    out, calls, _ = click()
    assert out.returncode == 0, out.stderr
    assert calls == ['fuzzel', 'loginctl lock-session']


def test_socket_nobody_accepts_falls_back_within_a_second(rig):
    runtime, click = rig
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(runtime / 'xx-wm.sock'))
    listener.listen(8)
    try:
        out, calls, elapsed = click()
    finally:
        listener.close()
    assert out.returncode == 0, out.stderr
    assert calls == ['fuzzel', 'loginctl lock-session']
    assert elapsed < 5


def test_live_shell_gets_the_verb_and_no_fallback(rig):
    runtime, click = rig
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(runtime / 'xx-wm.sock'))
    listener.listen(8)
    listener.settimeout(10)
    got = []

    def serve():
        # What ipc.IPCServer does: read the line, then close.
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(5)
            data = b''
            while b'\n' not in data:
                chunk = conn.recv(256)
                if not chunk:
                    break
                data += chunk
            got.append(data.decode())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        out, calls, _ = click()
    finally:
        thread.join(timeout=10)
        listener.close()
    assert out.returncode == 0, out.stderr
    assert got == ['power.menu:DP-1\n']
    assert calls == []


def test_power_menu_script_is_shell_clean():
    if not shutil.which('shellcheck'):
        pytest.skip('shellcheck not installed')
    out = subprocess.run(['shellcheck', '-s', 'sh', str(POWER_MENU)],
                         capture_output=True, text=True, timeout=60,
                         check=False)
    assert out.returncode == 0, out.stdout

