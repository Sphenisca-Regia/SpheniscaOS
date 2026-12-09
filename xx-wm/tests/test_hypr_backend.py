# SPDX-License-Identifier: MPL-2.0
"""The Hyprland backend against a fake xx-hypr-ipc helper (a script that
speaks the helper's JSON lines). No Hyprland is involved: conftest removes
HYPRLAND_INSTANCE_SIGNATURE, and the tests set it only to a dummy value."""
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'launcher' / 'src'))

import hypr_backend  # noqa: E402
import xxwm_backend  # noqa: E402
from toplevel_manager import ToplevelManager  # noqa: E402

FAKE_HELPER = '''\
import json, os, sys
here = os.environ['FAKE_HELPER_DIR']
def log(text):
    with open(os.path.join(here, 'log'), 'a') as f:
        f.write(text + '\\n')
def say(obj):
    sys.stdout.write(json.dumps(obj) + '\\n')
    sys.stdout.flush()
def windows(focus):
    return {'windows': [
        {'id': '0xa1', 'app_id': 'foot', 'title': '~', 'focused': focus == '0xa1'},
        {'id': '0xb2', 'app_id': 'org.gnome.Calls', 'title': 'Calls',
         'focused': focus == '0xb2'},
    ]}
if sys.argv[1:] != ['shell']:
    sys.exit(2)
log('start')
say({'connected': True})
sys.stdout.write('not json\\n[1, 2]\\n\\n')
say(windows('0xb2'))
for line in sys.stdin:
    log(line.strip())
    req = json.loads(line)
    if req['op'] == 'die':
        sys.exit(3)
    if req['op'] == 'activate':
        say(windows(req['id']))
    say({'reply': req['op'], 'ok': req['id'] != '0xdead'})
log('eof')
'''


@pytest.fixture
def helper(tmp_path, monkeypatch):
    path = tmp_path / 'xx-hypr-ipc'
    path.write_text(f'#!{sys.executable} -I\n{FAKE_HELPER}')
    path.chmod(0o755)
    monkeypatch.setenv('FAKE_HELPER_DIR', str(tmp_path))
    return path


def _log(tmp_path):
    try:
        return (tmp_path / 'log').read_text().splitlines()
    except FileNotFoundError:
        return []


def _wait(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_helper_is_found_where_the_session_puts_it(tmp_path, monkeypatch):
    monkeypatch.setattr(hypr_backend, '_PREFIXES', ())
    monkeypatch.setenv('PATH', str(tmp_path / 'empty'))
    monkeypatch.delenv('XX_WM_LIBEXEC', raising=False)
    assert hypr_backend.helper_path() is None
    libexec = tmp_path / 'libexec'
    libexec.mkdir()
    exe = libexec / 'xx-hypr-ipc'
    exe.write_text('#!/bin/sh\n')
    monkeypatch.setenv('XX_WM_LIBEXEC', str(libexec))
    assert hypr_backend.helper_path() is None  # not executable
    exe.chmod(0o755)
    assert hypr_backend.helper_path() == str(exe)
    other = tmp_path / 'other'
    other.write_text('#!/bin/sh\n')
    other.chmod(0o755)
    monkeypatch.setenv('XX_HYPR_IPC', str(other))
    assert hypr_backend.helper_path() == str(other)


def test_present_needs_hyprland_and_the_helper(helper, monkeypatch):
    monkeypatch.setattr(hypr_backend, '_PREFIXES', ())
    monkeypatch.setenv('XX_HYPR_IPC', str(helper))
    assert not hypr_backend.present()
    monkeypatch.setenv('HYPRLAND_INSTANCE_SIGNATURE', 'test_0_0')
    assert hypr_backend.present()
    monkeypatch.setenv('XX_HYPR_IPC', str(helper) + '.missing')
    monkeypatch.setenv('PATH', '/nonexistent')
    monkeypatch.delenv('XX_WM_LIBEXEC', raising=False)
    assert not hypr_backend.present()


def test_manager_lists_windows_and_routes_activate_and_close(helper, tmp_path):
    manager = ToplevelManager(backend=hypr_backend.HyprBackend(helper=str(helper)))
    try:
        assert manager.available
        assert _wait(lambda: len(manager.list()) == 2)
        assert manager.activated_app_id() == 'org.gnome.Calls'
        manager.activate('0xa1')
        assert _wait(lambda: manager.activated_app_id() == 'foot')
        manager.close('0xdead')
        assert _wait(lambda: len(_log(tmp_path)) == 3)
        requests = [json.loads(line) for line in _log(tmp_path)[1:]]
        assert requests == [{'op': 'activate', 'id': '0xa1'},
                            {'op': 'close', 'id': '0xdead'}]
    finally:
        manager._backend.shutdown()
    assert manager._backend.join(timeout=5)
    assert _wait(lambda: _log(tmp_path)[-1:] == ['eof'])


def test_a_helper_that_dies_is_started_again(helper, tmp_path):
    backend = hypr_backend.HyprBackend(helper=str(helper))
    seen = []
    backend.connect(lambda h, a, t: seen.append((h, a)))
    try:
        assert _wait(lambda: len(seen) == 2)
        backend._send({'op': 'die'})
        assert _wait(lambda: _log(tmp_path).count('start') == 2)
        # The same list again: nothing new for the manager.
        time.sleep(0.2)
        assert seen == [('0xa1', 'foot'), ('0xb2', 'org.gnome.Calls')]
        backend.activate('0xa1')
        assert _wait(lambda: '{"op": "activate", "id": "0xa1"}' in _log(tmp_path))
    finally:
        backend.shutdown()
    assert backend.join(timeout=5)


def test_requests_without_a_helper_are_dropped(caplog):
    backend = hypr_backend.HyprBackend(helper='/nonexistent/xx-hypr-ipc')
    backend.activate('0xa1')
    backend.close('0xa1')
    assert 'not running' in caplog.text


def test_lines_the_backend_does_not_know_are_ignored():
    backend = hypr_backend.HyprBackend(helper='/nonexistent')
    seen = []
    backend._manager_cb = lambda h, a, t: seen.append(h)
    for line in ('', 'null', '"x"', '{"windows": 3}', '{"locked": true}',
                 '{"mode": "desk"}', '{"connected": false}',
                 '{"reply": "close", "ok": false, "error": "no window 0x1"}'):
        backend.feed(line)
    assert seen == []
    backend.feed('{"windows": [{"id": "0x1", "app_id": "foot"}]}')
    assert seen == ['0x1']


def test_default_backend_prefers_hyprland_then_xxwm(helper, tmp_path, monkeypatch):
    import toplevel_manager
    monkeypatch.setenv('XX_HYPR_IPC', str(helper))
    sock = tmp_path / 'xxwm.sock'
    monkeypatch.setenv('XXWM_SOCKET', str(sock))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock))
    try:
        # river: no signature, so the xxwm socket wins as before.
        backend = toplevel_manager._make_default_backend()
        assert type(backend) is xxwm_backend.XxwmBackend
        # Hyprland: the helper wins, even over a stale xxwm socket.
        monkeypatch.setenv('HYPRLAND_INSTANCE_SIGNATURE', 'test_0_0')
        backend = toplevel_manager._make_default_backend()
        assert isinstance(backend, hypr_backend.HyprBackend)
    finally:
        srv.close()
        os.unlink(sock)


# -- bounded shutdown ---------------------------------------------------------

STUCK_HELPER = """\
import json, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
sys.stdout.write(json.dumps({'windows': []}) + '\\n')
sys.stdout.flush()
sys.stdin.close()
while True:
    time.sleep(1)
"""


def test_shutdown_kills_a_helper_that_ignores_its_stdin(tmp_path, monkeypatch):
    """The helper ends when its stdin closes; one that does not is killed
    _STOP_GRACE later, so the worker (and join) always end."""
    monkeypatch.setattr(hypr_backend, '_STOP_GRACE', 0.3)
    path = tmp_path / 'xx-hypr-ipc'
    path.write_text(f'#!{sys.executable} -I\n{STUCK_HELPER}')
    path.chmod(0o755)
    backend = hypr_backend.HyprBackend(helper=str(path))
    backend.connect(lambda h, a, t: None)
    assert _wait(lambda: backend._proc is not None)
    proc = backend._proc
    started = time.monotonic()
    backend.shutdown()
    assert backend.join(timeout=5)
    assert time.monotonic() - started < 3
    assert proc.poll() is not None


def test_join_without_a_worker_is_immediate():
    assert hypr_backend.HyprBackend(helper='/nonexistent').join(timeout=0)


# -- the lock state -----------------------------------------------------------

LOCKED_HELPER = """\
import os, sys, time
if sys.argv[1:] != ['locked']:
    sys.exit(2)
mode = os.environ['FAKE_LOCKED']
if mode == 'hang':
    time.sleep(60)
if mode == 'fail':
    sys.stderr.write('xx-hypr-ipc: no Hyprland\\n')
    sys.exit(1)
sys.stdout.write(mode + '\\n')
"""


@pytest.fixture
def locked_helper(tmp_path):
    path = tmp_path / 'xx-hypr-ipc-locked'
    path.write_text(f'#!{sys.executable} -I\n{LOCKED_HELPER}')
    path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize('mode, want', [
    ('true', True), ('false', False), ('maybe', None), ('fail', None)])
def test_locked_reads_the_helper(locked_helper, monkeypatch, mode, want):
    monkeypatch.setenv('FAKE_LOCKED', mode)
    assert hypr_backend.locked(helper=locked_helper) is want


def test_locked_gives_up_at_its_timeout(locked_helper, monkeypatch):
    monkeypatch.setenv('FAKE_LOCKED', 'hang')
    started = time.monotonic()
    assert hypr_backend.locked(timeout=0.3, helper=locked_helper) is None
    assert time.monotonic() - started < 5


def test_locked_without_a_helper_is_unknown(monkeypatch):
    monkeypatch.setattr(hypr_backend, 'helper_path', lambda: None)
    assert hypr_backend.locked() is None


class FakeHyprland:
    """Hyprland's request socket in a temp dir: one request per connection,
    answered from ``answers`` and closed (as Hyprland v0.57.2 does,
    src/ipc/s1/Unix.cpp). Every wait is bounded."""

    def __init__(self, root: Path, answers: dict[str, str]):
        self.root = root
        self.answers = answers
        self.requests: list[str] = []
        self.dir = root / 'hypr' / 'fake_sig'
        self.dir.mkdir(parents=True)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(self.dir / '.socket.sock'))
        self.sock.listen(8)
        self.sock.settimeout(0.1)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            with conn:
                conn.settimeout(2)
                try:
                    req = conn.recv(65536).decode()
                except OSError:
                    continue
                self.requests.append(req)
                conn.sendall(self.answers.get(req, 'unknown request').encode())

    def close(self):
        self._stop.set()
        self._thread.join(timeout=5)
        self.sock.close()


def _real_helper() -> str | None:
    """A built xx-hypr-ipc: $XX_HYPR_IPC_TEST_BIN or the crate's target dir
    (the Rust build runs elsewhere; without one these tests skip)."""
    crate = Path(__file__).parent.parent / 'hypr-ipc' / 'target'
    for path in (os.environ.get('XX_HYPR_IPC_TEST_BIN'),
                 crate / 'debug' / 'xx-hypr-ipc',
                 crate / 'release' / 'xx-hypr-ipc'):
        if path and os.access(path, os.X_OK):
            return str(path)
    return None


@pytest.fixture
def fake_hyprland(tmp_path, monkeypatch):
    fakes = []

    def make(answers):
        fake = FakeHyprland(tmp_path / 'run', answers)
        fakes.append(fake)
        monkeypatch.setenv('XDG_RUNTIME_DIR', str(fake.root))
        monkeypatch.setenv('HYPRLAND_INSTANCE_SIGNATURE', 'fake_sig')
        monkeypatch.delenv('XX_HYPR_SOCKET_DIR', raising=False)
        return fake

    yield make
    for fake in fakes:
        fake.close()


@pytest.mark.parametrize('answer, want', [
    ('{"locked": true}', True), ('{"locked": false}', False),
    ('{"locked": 3}', None)])
def test_locked_through_the_real_helper(fake_hyprland, answer, want):
    real = _real_helper()
    if real is None:
        pytest.skip('no built xx-hypr-ipc (set XX_HYPR_IPC_TEST_BIN)')
    fake = fake_hyprland({'j/locked': answer})
    assert hypr_backend.locked(helper=real) is want
    assert fake.requests == ['j/locked']


@pytest.fixture
def _no_window_leak():
    """Leave sys.modules['window'] as it was: other files import window
    against fake gi and must not get this real one."""
    saved = {n: m for n, m in sys.modules.items() if n == 'window'}
    yield
    sys.modules.pop('window', None)
    sys.modules.update(saved)


@pytest.mark.usefixtures('_no_window_leak')
@pytest.mark.parametrize('pin_hash', [None, 'helper$'])
@pytest.mark.parametrize('answer, shown_want', [
    ('{"locked": true}', [1]), ('{"locked": false}', [])])
def test_restarted_shell_retakes_the_lock_through_the_real_helper(
        fake_hyprland, monkeypatch, pin_hash, answer, shown_want):
    """End to end: the shell's startup retake asks the built helper, the
    helper asks the fake Hyprland, and a locked session gets the lock back
    with or without a PIN (design 4.4)."""
    real = _real_helper()
    if real is None:
        pytest.skip('no built xx-hypr-ipc (set XX_HYPR_IPC_TEST_BIN)')
    try:
        import window
    except Exception as exc:  # pragma: no cover - env without GTK/Adw
        pytest.skip('window not importable: %s' % exc)
    from types import SimpleNamespace
    fake = fake_hyprland({'j/locked': answer})
    monkeypatch.setattr(hypr_backend, 'helper_path', lambda: real)
    # Other tests may leave a GLib stub without idle_add in window.
    monkeypatch.setattr(window.GLib, 'idle_add', lambda fn, *a: fn(*a),
                        raising=False)
    shown = []
    shell = SimpleNamespace(config=SimpleNamespace(pin_hash=pin_hash),
                            is_locked=lambda: False,
                            _show_lock_screen=lambda: shown.append(1))
    shell._retake_lock_now = (
        lambda: window.ShellWindow._retake_lock_now(shell))
    window.ShellWindow._retake_hypr_lock(shell, start=lambda work: work())
    assert shown == shown_want
    assert fake.requests == ['j/locked']
