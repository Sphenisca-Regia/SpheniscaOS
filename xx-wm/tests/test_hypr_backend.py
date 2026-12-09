# SPDX-License-Identifier: MPL-2.0
"""The Hyprland backend against a fake xx-hypr-ipc helper (a script that
speaks the helper's JSON lines). No Hyprland is involved: conftest removes
HYPRLAND_INSTANCE_SIGNATURE, and the tests set it only to a dummy value."""
import json
import os
import socket
import sys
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
