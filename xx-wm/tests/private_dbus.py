# SPDX-License-Identifier: MPL-2.0
"""A private dbus-daemon for tests, with a deadline on every step.

Tests start their own bus with this rather than Gio.TestDBus. GTestDBus
forks a watcher child without exec (GLib 2.90.2, gio/gtestdbus.c,
watcher_init); in a threaded pytest process that child can deadlock in
GLib before it ever sees its parent go, and it then lives on with a copy
of pytest's memory. A plain dbus-daemon subprocess has no such child."""
from __future__ import annotations

import os
import selectors
import subprocess
import time

START_TIMEOUT = 10.0
STOP_TIMEOUT = 5.0


def _read_address(proc: subprocess.Popen, timeout: float) -> str:
    deadline = time.monotonic() + timeout
    buf = b''
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    try:
        while b'\n' not in buf:
            left = deadline - time.monotonic()
            if left <= 0 or not sel.select(left):
                raise TimeoutError(
                    f'dbus-daemon printed no address in {timeout}s')
            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                raise RuntimeError(
                    f'dbus-daemon exited early (rc={proc.poll()})')
            buf += chunk
    finally:
        sel.close()
    return buf.split(b'\n', 1)[0].decode().strip()


def start(extra_args: list[str] | None = None,
          timeout: float = START_TIMEOUT) -> tuple[subprocess.Popen, str]:
    """Start dbus-daemon --nofork and return it with its address. Without
    extra_args it is a --session bus."""
    args = extra_args if extra_args is not None else ['--session']
    proc = subprocess.Popen(
        ['dbus-daemon', *args, '--nofork', '--print-address=1'],
        stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    try:
        return proc, _read_address(proc, timeout)
    except BaseException:
        stop(proc)
        raise


def stop(proc: subprocess.Popen, timeout: float = STOP_TIMEOUT) -> None:
    """Terminate, then kill if it does not go within the timeout."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=timeout)
    if proc.stdout is not None:
        proc.stdout.close()
