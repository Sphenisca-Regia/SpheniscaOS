# SPDX-License-Identifier: MPL-2.0
"""Decline a call with a text: who can get one, when it goes out, and what
the user is told when it does not."""
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import call_reply
import call_wiring

SRC = Path(__file__).parent.parent / 'launcher' / 'src'
CALL = '/org/freedesktop/ModemManager1/Call/3'


@pytest.mark.parametrize('number, expected', [
    ('+15550001111', True), ('(555) 000-1111', True), ('72727', True),
    ('', False), (None, False), ('   ', False), ('Unknown', False),
    ('anonymous', False), ('+', False), ('12', False), ('BANK-24', False),
])
def test_who_can_get_a_text(number, expected):
    assert call_reply.can_text(number) is expected


def test_available_when_the_daemon_runs_or_can_start(monkeypatch):
    import modem_monitor
    owned, startable = [False], [False]
    monkeypatch.setattr(
        modem_monitor, 'bus_name_has_owner', lambda _n: owned[0])
    monkeypatch.setattr(
        modem_monitor, 'bus_name_activatable', lambda _n: startable[0])
    assert call_reply.available() is False
    startable[0] = True
    assert call_reply.available() is True
    owned[0], startable[0] = True, False
    assert call_reply.available() is True


def test_replies_fit_one_text_each():
    for text in call_reply.REPLIES:
        assert text.isascii() and len(text) <= 160


# -- the answer screen's flow --------------------------------------------

def _ui(monkeypatch, hangup, live=True):
    import call_ui
    monkeypatch.setattr(call_ui.GLib, 'timeout_add_seconds', lambda *_a: 7)
    monkeypatch.setattr(call_ui.GLib, 'source_remove', lambda *_a: True)
    ui = SimpleNamespace(
        sent=[], results=[], finished=[], _pending_action=None,
        _replied_paths=set(),
        _action_path=None, _close_src=None, _surface_live=True,
        _incoming_path=CALL, _current_number='+15550001111',
        _live_snapshot=[SimpleNamespace(path=CALL)] if live else [],
        _hangup_fn=hangup, _on_action_timeout=lambda: False,
        _cancel_action_timeout=lambda: None)
    ui._reply_fn = lambda number, text, done: (
        ui.sent.append((number, text)), done(call_reply.SENT))
    ui._on_reply_result = ui.results.append
    ui._finish_decline = lambda path, ok, err: ui.finished.append((path, ok))
    ui._begin_call_action = (
        lambda *a: call_ui.CallUI._begin_call_action(ui, *a))
    ui.tap = lambda text='Later': call_ui.CallUI._on_reply_clicked(
        ui, None, text)
    return ui


def test_text_goes_out_once_the_call_is_declined(monkeypatch):
    pending = []
    ui = _ui(monkeypatch, lambda path, done: pending.append((path, done)))
    ui.tap()
    ui.tap('Twice')
    assert [path for path, _ in pending] == [CALL]
    assert ui.sent == []
    ui._current_number = '+15559999999'  # another call took the screen
    pending[0][1](True, None)
    assert ui.sent == [('+15550001111', 'Later')]
    assert ui.finished == [(CALL, True)]


def test_text_goes_out_even_when_the_screen_closed_first(monkeypatch):
    pending = []
    ui = _ui(monkeypatch, lambda path, done: pending.append(done))
    ui.tap()
    ui._surface_live = False
    ui._live_snapshot = []
    pending[0](True, None)
    assert ui.finished == []
    assert ui.sent == [('+15550001111', 'Later')]


def test_caller_who_gave_up_first_still_gets_the_text(monkeypatch):
    ui = _ui(monkeypatch, lambda _p, done: done(False, 'gone'), live=False)
    ui.tap()
    assert ui.sent == [('+15550001111', 'Later')]


def test_no_text_while_the_call_still_rings(monkeypatch):
    ui = _ui(monkeypatch, lambda _p, done: done(False, 'modem busy'))
    ui.tap()
    assert ui.sent == []
    assert ui.results == [call_reply.FAILED]


def test_a_redrawn_screen_cannot_send_a_second_text(monkeypatch):
    pending = []
    ui = _ui(monkeypatch, lambda path, done: pending.append(done))
    ui.tap()
    ui._pending_action = None  # what show_incoming does on every snapshot
    ui.tap('Twice')
    assert len(pending) == 1
    pending[0](True, None)
    ui.tap('Again')
    assert len(pending) == 1
    assert ui.sent == [('+15550001111', 'Later')]


def test_a_refused_hangup_can_be_tried_again(monkeypatch):
    answers = [(False, 'modem busy'), (True, None)]
    ui = _ui(monkeypatch, lambda _p, done: done(*answers.pop(0)))
    ui.tap()
    ui.tap('Second try')
    assert ui.sent == [('+15550001111', 'Second try')]


def test_no_call_no_text(monkeypatch):
    ui = _ui(monkeypatch, lambda _p, done: done(True, None))
    ui._incoming_path = None
    ui.tap()
    assert ui.sent == []


# -- what the user is told -----------------------------------------------

@pytest.mark.parametrize('status, summary', [
    (call_reply.SENT, None),
    (call_reply.FAILED, 'Reply not sent'),
    (call_reply.UNKNOWN, 'Reply may not have been sent'),
])
def test_notice(status, summary):
    posted, surfaced = [], []
    shade = SimpleNamespace(add_notification=lambda *a: posted.append(a))
    app = SimpleNamespace(surface_own_notice=lambda *a: surfaced.append(a))
    wiring = call_wiring.CallWiring(SimpleNamespace(
        _ensure_shade=lambda: shade, get_application=lambda: app))
    wiring._on_reply_result(status)
    assert [a[2] for a in posted] == ([summary] if summary else [])
    assert all(a[0] == call_reply.REPLY_NOTIF_ID for a in posted)
    assert surfaced == posted


@pytest.mark.parametrize('locked, shade_open, banners', [
    (False, False, 1), (True, False, 0), (False, True, 0)])
def test_notice_is_shown_where_the_owner_looks(locked, shade_open, banners):
    import main
    app_class = next(
        c for c in vars(main).values()
        if isinstance(c, type) and 'surface_own_notice' in vars(c))
    shown, refreshed = [], []
    app = SimpleNamespace(
        _refresh_lock_notifications=lambda: refreshed.append(1),
        _banner_locked=lambda: locked, _shade_visible=lambda: shade_open,
        _ensure_banner=lambda: SimpleNamespace(
            show_notification=lambda *a: shown.append(a)))
    app_class.surface_own_notice(app, 1, 'Phone', 'Reply not sent', '', 'x')
    assert (len(refreshed), len(shown)) == (1, banners)


# -- the real screen, on a real session bus ------------------------------

_SCRIPT = r'''
import os
import sys

src_dir, run_dir = sys.argv[1], sys.argv[2]
os.environ['GDK_BACKEND'] = 'broadway'
home = os.path.join(run_dir, 'home')
os.makedirs(home, exist_ok=True)
os.environ['HOME'] = home
os.environ['XDG_CONFIG_HOME'] = os.path.join(home, '.config')
os.environ['XDG_RUNTIME_DIR'] = run_dir
_common = src_dir
while not os.path.isdir(os.path.join(_common, 'common', 'xx_testing')):
    _common = os.path.dirname(_common)
sys.path.insert(0, os.path.join(_common, 'common'))
from xx_testing import broadway_display
broadway, display = broadway_display.start(run_dir=run_dir)
os.environ['BROADWAY_DISPLAY'] = display
try:
    sys.path.insert(0, src_dir)
    import gi
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gio, GLib, Gtk
    Gtk.init()
    import call_reply
    import call_ui
    from modem_monitor import TXXT_BUS_NAME

    XML = """<node><interface name="io.piercingxx.TxxT1"><method name="Send">
    <arg direction="in" type="s"/><arg direction="in" type="s"/>
    <arg direction="out" type="x"/></method></interface></node>"""
    got, mode, held, results = [], ['answer'], [], []

    def on_call(_c, _s, _p, _i, _m, params, invocation):
        got.append(params.unpack())
        if mode[0] == 'answer':
            invocation.return_value(GLib.Variant('(x)', (1,)))
        elif mode[0] == 'refuse':
            invocation.return_dbus_error('io.piercingxx.TxxT.Error', 'no')
        else:
            held.append(invocation)

    # The service gets its own connection, like the real daemon.
    server = Gio.DBusConnection.new_for_address_sync(
        os.environ['DBUS_SESSION_BUS_ADDRESS'],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
        | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    server.register_object(
        call_reply.OBJECT_PATH,
        Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], on_call, None, None)
    Gio.bus_own_name_on_connection(
        server, TXXT_BUS_NAME, Gio.BusNameOwnerFlags.NONE, None, None)

    def pump(done):
        loop = GLib.MainContext.default()
        late = []
        GLib.timeout_add_seconds(20, lambda: late.append(1) or False)
        while not done():
            assert not late, 'timed out'
            loop.iteration(True)

    def send(timeout_ms=5000):
        del results[:]
        call_reply.send_text(
            '+15550001111', 'Hi', results.append, timeout_ms=timeout_ms)
        pump(lambda: results)
        return results[0]

    pump(lambda: server.call_sync(
        'org.freedesktop.DBus', '/org/freedesktop/DBus',
        'org.freedesktop.DBus', 'NameHasOwner',
        GLib.Variant('(s)', (TXXT_BUS_NAME,)), None, 0, 5000,
        None).unpack()[0])
    assert send() == call_reply.SENT
    assert got == [('+15550001111', 'Hi')]
    mode[0] = 'refuse'
    assert send() == call_reply.FAILED
    mode[0] = 'hold'
    assert send(300) == call_reply.UNKNOWN
    mode[0] = 'answer'
    print('BUS OK')

    offered = [True]
    hung = []
    done = []
    ui = call_ui.CallUI(
        hangup_fn=lambda path, cb: hung.append(path) or cb(True, None),
        reply_available_fn=lambda: offered[0], on_reply_result=done.append)
    box, choices = ui._reply_box, ui._reply_choices
    ui.show_incoming('Mom', '+15550001111', '/c/1')
    assert box.get_visible() and not choices.get_visible()
    box.get_last_child().emit('clicked')
    assert choices.get_visible()
    ui.show_incoming('Mom', '+15550001111', '/c/1')
    assert choices.get_visible(), 'a snapshot folded the open list'
    page = ui._stack.get_child_by_name('incoming').get_child()
    if isinstance(page, Gtk.Viewport):
        page = page.get_child()
    print('MIN', page.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
    assert page.measure(Gtk.Orientation.HORIZONTAL, -1)[0] <= 320
    del got[:]
    choices.get_first_child().emit('clicked')
    pump(lambda: done)
    assert hung == ['/c/1'] and done == [call_reply.SENT]
    assert got == [('+15550001111', call_reply.REPLIES[0])]
    ui.show_incoming('Mom', '+15550001111', '/c/2')
    assert box.get_visible() and not choices.get_visible()
    ui.show_incoming('', '', '/c/3')
    assert not box.get_visible(), 'withheld caller'
    offered[0] = False
    ui.show_incoming('Mom', '+15550001111', '/c/4')
    assert not box.get_visible(), 'no text service'
    ui.end_call()
    print('SCREEN OK')
finally:
    broadway.terminate()
'''


def test_real_screen_and_bus(tmp_path):
    for tool in ('gtk4-broadwayd', 'dbus-run-session'):
        if shutil.which(tool) is None:
            pytest.skip(f'needs {tool}')
    pytest.importorskip('gi')
    run_dir = tmp_path / 'run'
    run_dir.mkdir()
    script = tmp_path / 'call_reply_screen.py'
    script.write_text(_SCRIPT)
    proc = subprocess.run(
        ['dbus-run-session', '--', sys.executable, str(script), str(SRC),
         str(run_dir)],
        capture_output=True, text=True, timeout=120, check=False)
    assert 'BUS OK' in proc.stdout and 'SCREEN OK' in proc.stdout, (
        proc.returncode, proc.stdout[-2000:], proc.stderr[-3000:])
