# SPDX-License-Identifier: MPL-2.0
"""fprint_client against a fake fprintd on a private bus: enrol, verify
match and miss, the retry limits, no device and a device that goes away;
plus the pure helpers and the FingerprintGate rules."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


def _need_bus():
    if shutil.which('dbus-daemon') is None:
        pytest.skip('dbus-daemon is not installed')
    pytest.importorskip('gi.repository.Gio')


@pytest.fixture
def bus(monkeypatch):
    _need_bus()
    from gi.repository import Gio

    import private_dbus
    monkeypatch.delenv('DBUS_SESSION_BUS_ADDRESS', raising=False)
    # A plain dbus-daemon, not Gio.TestDBus: its forked watcher child can
    # deadlock and outlive pytest (see private_dbus).
    daemon, address = private_dbus.start()
    conns = []

    def connect():
        c = Gio.DBusConnection.new_for_address_sync(
            address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        conns.append(c)
        return c

    try:
        yield address, connect
    finally:
        for c in conns:
            if not c.is_closed():
                c.close_sync(None)
        private_dbus.stop(daemon)


def spin(cond, timeout=3.0):
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        ctx.iteration(False)
        time.sleep(0.002)
    return True


def settle(seconds=0.15):
    spin(lambda: False, seconds)


def fake(address, **kw):
    from fake_fprintd import FakeFprintd
    return FakeFprintd(address, **kw)


# --- probe and lists ------------------------------------------------------

def test_probe_without_fprintd_is_no_device(bus):
    import fprint_client as fc
    _address, connect = bus
    got = []
    fc.probe(connect(), got.append)
    assert spin(lambda: got)
    assert got == ['no-device']


def test_probe_with_fprintd_but_no_sensor_is_no_device(bus):
    import fprint_client as fc
    address, connect = bus
    fake(address, has_device=False)
    got = []
    fc.probe(connect(), got.append)
    assert spin(lambda: got)
    assert got == ['no-device']


def test_probe_none_then_enrolled(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address)
    conn = connect()
    got = []
    fc.probe(conn, got.append)
    assert spin(lambda: got)
    assert got == ['none']
    fp.enrolled = ['right-thumb']
    got.clear()
    fc.probe(conn, got.append)
    assert spin(lambda: got)
    assert got == ['enrolled']


def test_list_and_delete(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address, enrolled=['right-index-finger', 'left-thumb'])
    conn = connect()
    got = []
    fc.list_fingers(conn, lambda f, k: got.append((f, k)))
    assert spin(lambda: got)
    assert got == [(['right-index-finger', 'left-thumb'], None)]
    done = []
    fc.delete_finger(conn, 'left-thumb', lambda ok, k: done.append((ok, k)))
    assert spin(lambda: done)
    assert done == [(True, None)]
    assert fp.enrolled == ['right-index-finger']
    assert not fp.claimed
    done.clear()
    fc.delete_all(conn, lambda ok, k: done.append((ok, k)))
    assert spin(lambda: done)
    assert done == [(True, None)] and fp.enrolled == [] and not fp.claimed


def test_delete_while_device_busy_reports_busy(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    fp.claim_error = 'AlreadyInUse'
    done = []
    fc.delete_finger(connect(), 'right-thumb',
                     lambda ok, k: done.append((ok, k)))
    assert spin(lambda: done)
    assert done == [(False, 'busy')]
    assert fp.enrolled == ['right-thumb']


# --- verify ---------------------------------------------------------------

def _verify(conn, **kw):
    import fprint_client as fc
    events = []
    op = fc.Verify(conn, lambda e, v: events.append((e, v)), **kw).start()
    return op, events


def test_verify_match(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    op, events = _verify(connect())
    assert spin(lambda: ('ready', None) in events)
    assert fp.claimed and fp.verifying
    fp.emit('VerifyStatus', 'verify-retry-scan', False)
    fp.emit('VerifyStatus', 'verify-match', True)
    assert spin(lambda: ('match', None) in events)
    assert events[1][0] == 'retry' and events[1][1]
    assert not op.active
    assert spin(lambda: not fp.claimed)
    assert 'VerifyStop' in fp.calls and 'Release' in fp.calls


def test_verify_no_match_stops_without_retry(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    op, events = _verify(connect())
    assert spin(lambda: events)
    fp.emit('VerifyStatus', 'verify-no-match', True)
    assert spin(lambda: ('stopped', None) in events)
    assert [e for e, _ in events] == ['ready', 'no-match', 'stopped']
    assert spin(lambda: not fp.claimed)


def test_verify_no_match_restarts_while_allowed_then_gate_closes(
        bus, tmp_path):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    gate = fc.FingerprintGate(path=str(tmp_path / 'g.json'), boot_id='b1')
    gate.note_pin()
    events = []

    def on_event(e, v):
        events.append(e)
        if e == 'no-match':
            gate.note_no_match()

    fc.Verify(connect(), on_event,
              should_retry=lambda: gate.allowed()[0]).start()
    for n in range(fc.FP_MAX_FAILS):
        assert spin(lambda n=n: events.count('ready') == n + 1)
        fp.emit('VerifyStatus', 'verify-no-match', True)
    assert spin(lambda: 'stopped' in events)
    assert events.count('no-match') == fc.FP_MAX_FAILS
    assert events.count('ready') == fc.FP_MAX_FAILS
    assert gate.allowed() == (False, 'fails')
    assert spin(lambda: not fp.claimed)


def test_verify_ignores_a_forged_status(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    op, events = _verify(connect())
    assert spin(lambda: events)
    fp.emit('VerifyStatus', 'verify-match', True, conn=connect())
    settle()
    assert ('match', None) not in events and op.active
    op.cancel()


def test_verify_without_device(bus):
    address, connect = bus
    fake(address, has_device=False)
    _op, events = _verify(connect())
    assert spin(lambda: events)
    assert events == [('error', 'no-device')]


def test_verify_with_nothing_enrolled(bus):
    address, connect = bus
    fp = fake(address)
    _op, events = _verify(connect())
    assert spin(lambda: events)
    assert events == [('error', 'none')]
    assert spin(lambda: not fp.claimed)


def test_verify_device_lost(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    op, events = _verify(connect())
    assert spin(lambda: events)
    fp.vanish()
    assert spin(lambda: ('error', 'lost') in events)
    assert not op.active


def test_verify_disconnected_result_is_lost(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    _op, events = _verify(connect())
    assert spin(lambda: events)
    fp.emit('VerifyStatus', 'verify-disconnected', True)
    assert spin(lambda: ('error', 'lost') in events)


def test_verify_cancel_releases_and_stays_silent(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    op, events = _verify(connect())
    assert spin(lambda: events)
    op.cancel()
    assert spin(lambda: not fp.claimed)
    fp.emit('VerifyStatus', 'verify-match', True)
    settle()
    assert events == [('ready', None)]


def test_verify_cancel_before_claim_returns_still_releases(bus):
    address, connect = bus
    fp = fake(address, enrolled=['right-thumb'])
    op, events = _verify(connect())
    op.cancel()
    settle(0.3)
    assert events == []
    assert not fp.claimed


# --- enrol ----------------------------------------------------------------

def test_enroll_reports_stages_and_completes(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address, stages=3)
    events = []
    op = fc.Enroll(connect(), 'right-index-finger',
                   lambda e, v: events.append((e, v))).start()
    assert spin(lambda: events)
    assert events[0] == ('ready', 3)
    assert fp.enrolling == 'right-index-finger'
    fp.emit('EnrollStatus', 'enroll-stage-passed', False)
    fp.emit('EnrollStatus', 'enroll-finger-not-centered', False)
    fp.emit('EnrollStatus', 'enroll-stage-passed', False)
    fp.emit('EnrollStatus', 'enroll-completed', True)
    assert spin(lambda: events[-1][0] == 'done')
    assert events[1] == ('stage', (1, 3))
    assert events[2][0] == 'retry' and events[2][1]
    assert events[3] == ('stage', (2, 3))
    assert events[4] == ('done', (True, 'enroll-completed'))
    assert not op.active
    assert spin(lambda: not fp.claimed)
    assert fp.enrolled == ['right-index-finger']


def test_enroll_duplicate_fails_with_words(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address)
    events = []
    fc.Enroll(connect(), 'left-thumb',
              lambda e, v: events.append((e, v))).start()
    assert spin(lambda: events)
    fp.emit('EnrollStatus', 'enroll-duplicate', True)
    assert spin(lambda: events[-1][0] == 'done')
    assert events[-1] == ('done', (False, 'enroll-duplicate'))
    assert 'already' in fc.failure_text('enroll-duplicate')


def test_enroll_device_lost(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address)
    events = []
    fc.Enroll(connect(), 'left-thumb',
              lambda e, v: events.append((e, v))).start()
    assert spin(lambda: events)
    fp.vanish()
    assert spin(lambda: events[-1] == ('error', 'lost'))


def test_enroll_busy(bus):
    import fprint_client as fc
    address, connect = bus
    fp = fake(address)
    fp.claim_error = 'AlreadyInUse'
    events = []
    fc.Enroll(connect(), 'left-thumb',
              lambda e, v: events.append((e, v))).start()
    assert spin(lambda: events)
    assert events == [('error', 'busy')]


# --- pure helpers ---------------------------------------------------------

def test_fingers_and_labels():
    import fprint_client as fc
    assert len(set(fc.FINGERS)) == 10
    assert fc.next_finger([]) == 'right-index-finger'
    assert fc.next_finger(['right-index-finger']) == 'left-index-finger'
    assert fc.next_finger(list(fc.FINGERS)) is None
    assert fc.finger_label('left-little-finger') == 'Left little finger'
    assert fc.finger_label('') == 'Finger'


def test_enroll_final_and_texts():
    import fprint_client as fc
    assert fc.enroll_final('enroll-completed') == (True, True)
    assert fc.enroll_final('enroll-data-full') == (True, False)
    assert fc.enroll_final('enroll-stage-passed') == (False, False)
    assert fc.retry_text('verify-swipe-too-short')
    assert fc.retry_text('enroll-remove-and-retry')
    assert fc.retry_text('verify-match') == ''
    assert fc.failure_text('something-new')
    assert fc.enroll_prompt(0, 10) != fc.enroll_prompt(2, 10)
    assert fc.enroll_prompt(6, 10) != fc.enroll_prompt(2, 10)


def test_error_kind_maps_remote_names():
    from gi.repository import Gio
    import fprint_client as fc

    def remote(name):
        return Gio.DBusError.new_for_dbus_error(name, 'x')

    assert fc.error_kind(remote(
        'net.reactivated.Fprint.Error.NoSuchDevice')) == 'no-device'
    assert fc.error_kind(remote(
        'org.freedesktop.DBus.Error.ServiceUnknown')) == 'no-device'
    assert fc.error_kind(remote(
        'net.reactivated.Fprint.Error.AlreadyInUse')) == 'busy'
    assert fc.error_kind(remote(
        'net.reactivated.Fprint.Error.PermissionDenied')) == 'denied'
    assert fc.error_kind(remote(
        'net.reactivated.Fprint.Error.NoEnrolledPrints')) == 'none'
    assert fc.error_kind(remote(
        'org.freedesktop.DBus.Error.UnknownMethod')) == 'unsupported'
    assert fc.error_kind(remote(
        'org.freedesktop.DBus.Error.NoReply')) == 'unknown'


# --- the gate -------------------------------------------------------------

class _Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_gate_needs_the_pin_after_boot(tmp_path):
    import fprint_client as fc
    gate = fc.FingerprintGate(path=str(tmp_path / 'g.json'), boot_id='b1')
    assert gate.allowed() == (False, 'boot')
    gate.note_pin()
    assert gate.allowed() == (True, '')


def test_gate_survives_a_shell_restart_but_not_a_reboot(tmp_path):
    import fprint_client as fc
    path = str(tmp_path / 'xx-wm' / 'g.json')
    fc.FingerprintGate(path=path, boot_id='b1').note_pin()
    assert oct(os.stat(path).st_mode & 0o777) == '0o600'
    assert fc.FingerprintGate(path=path, boot_id='b1').allowed()[0]
    assert fc.FingerprintGate(path=path, boot_id='b2').allowed() == (
        False, 'boot')


def test_gate_counts_misses_and_a_pin_or_match_resets(tmp_path):
    import fprint_client as fc
    path = str(tmp_path / 'g.json')
    gate = fc.FingerprintGate(path=path, boot_id='b1')
    gate.note_pin()
    for _ in range(fc.FP_MAX_FAILS - 1):
        gate.note_no_match()
    assert gate.allowed()[0]
    gate.note_match()
    assert gate.fails == 0
    for _ in range(fc.FP_MAX_FAILS):
        gate.note_no_match()
    assert gate.allowed() == (False, 'fails')
    assert fc.FingerprintGate(path=path, boot_id='b1').allowed() == (
        False, 'fails')
    gate.note_pin()
    assert gate.allowed() == (True, '')


def test_gate_times_out_and_distrusts_a_clock_going_back(tmp_path):
    import fprint_client as fc
    clock = _Clock()
    gate = fc.FingerprintGate(path=str(tmp_path / 'g.json'), boot_id='b1',
                              clock=clock)
    gate.note_pin()
    clock.t += fc.STRONG_AUTH_S - 1
    assert gate.allowed()[0]
    clock.t += 2
    assert gate.allowed() == (False, 'timeout')
    gate.note_pin()
    clock.t -= 10
    assert gate.allowed() == (False, 'timeout')


def test_gate_fails_closed_on_a_bad_file(tmp_path):
    import fprint_client as fc
    path = tmp_path / 'g.json'
    path.write_text('{not json', encoding='utf-8')
    assert fc.FingerprintGate(path=str(path), boot_id='b1').allowed() == (
        False, 'boot')
    path.write_text(json.dumps({'boot': 'b1', 'pin_at': 'x'}),
                    encoding='utf-8')
    assert fc.FingerprintGate(path=str(path), boot_id='b1').allowed() == (
        False, 'boot')
    no_boot = fc.FingerprintGate(path=str(tmp_path / 'n.json'), boot_id='')
    no_boot.note_pin()
    assert fc.FingerprintGate(path=str(tmp_path / 'n.json'),
                              boot_id='').allowed() == (False, 'boot')


def test_sensor_bus_guard(monkeypatch):
    """XX_WM_NO_SENSOR_BUS (conftest sets it for every test and child
    process) keeps the real system_bus off the host's bus."""
    import importlib.util
    path = Path(__file__).parent.parent / 'launcher' / 'src' / 'fprint_client.py'
    spec = importlib.util.spec_from_file_location('fprint_client_guard', path)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert os.environ.get('XX_WM_NO_SENSOR_BUS') == '1'
    got = []
    fresh.system_bus(got.append)
    assert got == [None]
