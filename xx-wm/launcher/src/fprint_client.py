# SPDX-License-Identifier: MPL-2.0 AND MIT
# The finger order, the enrolment and retry wording and the final-status table
# are adapted from Omamobile (packages/omamobile-shell, commit c6d2172):
#
#   Copyright (c) 2026 Derek Ross
#
#   Permission is hereby granted, free of charge, to any person obtaining a
#   copy of this software and associated documentation files (the
#   "Software"), to deal in the Software without restriction, including
#   without limitation the rights to use, copy, modify, merge, publish,
#   distribute, sublicense, and/or sell copies of the Software, and to permit
#   persons to whom the Software is furnished to do so, subject to the
#   following conditions:
#
#   The above copyright notice and this permission notice shall be included
#   in all copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
#   OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
#   MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN
#   NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
#   DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
#   OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE
#   USE OR OTHER DEALINGS IN THE SOFTWARE.
"""fprintd over D-Bus (net.reactivated.Fprint), without blocking the main loop.

Everything here is asynchronous Gio on a connection the caller passes (the
system bus in the shell, a private test bus in the tests), so it works with
any libfprint device and does not care how a phone's sensor reaches fprintd.

- ``probe`` says whether the default device has a finger enrolled for us.
- ``Verify`` claims the device, runs one verification and keeps going after
  a miss while ``should_retry()`` says so.
- ``Enroll`` adds one finger and reports the stages.
- ``list_fingers``, ``delete_finger`` and ``delete_all`` back Settings.
- ``FingerprintGate`` holds the phone rules: the fingerprint is off after
  ``FP_MAX_FAILS`` misses, after a restart and after ``STRONG_AUTH_S``
  without the PIN, until the PIN is entered.

A match unlocks the phone, so signals are only taken from the unique name
that owns ``net.reactivated.Fprint`` when the operation starts and from the
device's own path: another client on the bus cannot forge a VerifyStatus.
If that name goes away mid-operation, the operation ends with ``lost``.
"""
from __future__ import annotations

import json
import os
import time

from gi.repository import Gio, GLib

BUS_NAME = 'net.reactivated.Fprint'
MANAGER_PATH = '/net/reactivated/Fprint/Manager'
MANAGER_IFACE = 'net.reactivated.Fprint.Manager'
DEVICE_IFACE = 'net.reactivated.Fprint.Device'
_DBUS = 'org.freedesktop.DBus'
_PROPS = 'org.freedesktop.DBus.Properties'

CALL_TIMEOUT_MS = 5_000
# Claim and EnrollStart may wait on a polkit prompt.
CLAIM_TIMEOUT_MS = 60_000

FINGERS = (
    'right-index-finger', 'left-index-finger', 'right-thumb', 'left-thumb',
    'right-middle-finger', 'left-middle-finger', 'right-ring-finger',
    'left-ring-finger', 'right-little-finger', 'left-little-finger',
)

_ENROLL_FINAL = {
    'enroll-completed': True,
    'enroll-failed': False,
    'enroll-data-full': False,
    'enroll-disconnected': False,
    'enroll-unknown-error': False,
    'enroll-duplicate': False,
}

_RETRY_TEXT = {
    'retry-scan': "Couldn't read that. Try again",
    'swipe-too-short': 'Lifted too soon. Hold your finger there a moment longer',
    'finger-not-centered': 'Press your whole finger on the sensor',
    'remove-and-retry': 'Lift your finger, then try again',
}

_FAILURE_TEXT = {
    'busy': 'The fingerprint sensor is busy. Try again in a moment',
    'denied': 'Adding a fingerprint was not allowed',
    'no-device': 'No fingerprint sensor found',
    'lost': 'The fingerprint sensor stopped responding',
    'no-space': 'Every finger is already added',
    'enroll-data-full': 'There is no room for more fingerprints',
    'enroll-duplicate': 'That fingerprint is already added',
    'enroll-disconnected': 'The fingerprint sensor stopped responding',
    'cancelled': 'Fingerprint setup was cancelled',
}


def finger_label(name: str) -> str:
    """'right-index-finger' -> 'Right index finger'."""
    words = [w for w in str(name or '').split('-') if w]
    if not words:
        return 'Finger'
    text = ' '.join(words)
    return text[0].upper() + text[1:]


def next_finger(enrolled) -> str | None:
    """The first finger in FINGERS that is not enrolled yet, or None."""
    taken = set(enrolled or ())
    for finger in FINGERS:
        if finger not in taken:
            return finger
    return None


def enroll_final(result: str) -> tuple[bool, bool]:
    """(finished, ok) for an EnrollStatus result."""
    if result in _ENROLL_FINAL:
        return True, _ENROLL_FINAL[result]
    return False, False


def retry_text(result: str) -> str:
    """Words for a verify-* or enroll-* retry result, '' when there are none."""
    result = str(result or '')
    for prefix in ('verify-', 'enroll-'):
        if result.startswith(prefix):
            return _RETRY_TEXT.get(result[len(prefix):], '')
    return ''


def failure_text(kind: str) -> str:
    """Words for an error kind or a failing EnrollStatus result."""
    return _FAILURE_TEXT.get(str(kind or ''),
                             "Fingerprint setup didn't work. Try again")


def enroll_prompt(done: int, total: int) -> str:
    """What the enrolment sheet asks for, by how far it has got."""
    if done <= 0:
        return 'Touch the sensor and hold until it buzzes'
    if total > 0 and done * 2 >= total:
        return 'Now the edges: lift, then touch with the side of your finger'
    return 'Lift, then touch again'


def enroll_progress(done: int, total: int) -> str:
    """'3 of 12 · Lift, then touch again' (no count when unknown)."""
    prompt = enroll_prompt(done, total)
    if total > 0:
        return '%d of %d · %s' % (min(done, total), total, prompt)
    return prompt


def error_kind(error) -> str:
    """A GLib.Error from a D-Bus call -> no-device, busy, denied, none,
    unsupported, cancelled, unknown or failed."""
    if not isinstance(error, GLib.Error):
        return 'failed'
    if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
        return 'cancelled'
    name = Gio.DBusError.get_remote_error(error) or ''
    if not name:
        if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
            return 'unknown'
        return 'failed'
    tail = name.rsplit('.', 1)[-1]
    if tail in ('NoSuchDevice', 'ServiceUnknown', 'NameHasNoOwner',
                'UnknownObject', 'ServiceNotFound', 'SpawnFailed',
                'SpawnChildExited'):
        return 'no-device'
    if tail in ('AlreadyInUse', 'ClaimDevice', 'Internal'):
        return 'busy'
    if tail in ('PermissionDenied', 'AccessDenied', 'NotAuthorized',
                'InteractiveAuthorizationRequired'):
        return 'denied'
    if tail == 'NoEnrolledPrints':
        return 'none'
    if tail in ('UnknownMethod', 'UnknownInterface'):
        return 'unsupported'
    if tail in ('Timeout', 'NoReply', 'TimedOut'):
        return 'unknown'
    return 'failed'


def _call(conn, path, iface, method, args, reply, done,
          timeout=CALL_TIMEOUT_MS, interactive=False, dest=BUS_NAME):
    """One async call; ``done(value_tuple, None)`` or ``done(None, error)``."""
    flags = (Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION if interactive
             else Gio.DBusCallFlags.NONE)

    def _finish(c, res):
        try:
            value = c.call_finish(res)
        except GLib.Error as e:
            done(None, e)
            return
        done(value.unpack() if value is not None else (), None)

    try:
        conn.call(dest, path, iface, method, args,
                  GLib.VariantType.new(reply) if reply else None,
                  flags, timeout, None, _finish)
    except (GLib.Error, TypeError) as e:
        done(None, e)


def open_device(conn, done) -> None:
    """``done((path, owner), None)`` for the default device and the unique
    name serving it, or ``done(None, kind)``."""
    if conn is None:
        done(None, 'no-device')
        return

    def _have_path(value, err):
        if err is not None:
            kind = error_kind(err)
            done(None, 'no-device' if kind in ('failed', 'unsupported')
                 else kind)
            return
        path = value[0]
        _call(conn, '/org/freedesktop/DBus', _DBUS, 'GetNameOwner',
              GLib.Variant('(s)', (BUS_NAME,)), '(s)',
              lambda v, e: done(None, 'no-device') if e is not None
              else done((path, v[0]), None),
              dest=_DBUS)

    _call(conn, MANAGER_PATH, MANAGER_IFACE, 'GetDefaultDevice', None,
          '(o)', _have_path)


def list_fingers(conn, done) -> None:
    """``done([finger, ...], None)`` or ``done(None, kind)``; no fingers
    enrolled is an empty list."""
    def _opened(dev, kind):
        if dev is None:
            done(None, kind)
            return

        def _listed(value, err):
            if err is not None:
                kind = error_kind(err)
                if kind == 'none':
                    done([], None)
                else:
                    done(None, kind)
                return
            done([str(f) for f in value[0]], None)

        _call(conn, dev[0], DEVICE_IFACE, 'ListEnrolledFingers',
              GLib.Variant('(s)', ('',)), '(as)', _listed)

    open_device(conn, _opened)


def probe(conn, done) -> None:
    """``done(state)``: 'enrolled', 'none', 'no-device' or 'unknown'
    (anything else: the caller keeps its last answer and asks again)."""
    def _listed(fingers, kind):
        if fingers is None:
            done('no-device' if kind == 'no-device' else 'unknown')
        else:
            done('enrolled' if fingers else 'none')

    list_fingers(conn, _listed)


def _claimed_call(conn, method, args, done) -> None:
    """Claim the default device, make one call on it, release it.
    ``done(True, None)`` or ``done(False, kind)``."""
    def _opened(dev, kind):
        if dev is None:
            done(False, kind)
            return
        path = dev[0]

        def _release_then(ok, kind):
            _call(conn, path, DEVICE_IFACE, 'Release', None, None,
                  lambda _v, _e: done(ok, kind))

        def _did(_value, err):
            if err is not None:
                _release_then(False, error_kind(err))
            else:
                _release_then(True, None)

        def _claimed(_value, err):
            if err is not None:
                done(False, error_kind(err))
                return
            _call(conn, path, DEVICE_IFACE, method, args, None, _did,
                  timeout=CLAIM_TIMEOUT_MS, interactive=True)

        _call(conn, path, DEVICE_IFACE, 'Claim', GLib.Variant('(s)', ('',)),
              None, _claimed, timeout=CLAIM_TIMEOUT_MS, interactive=True)

    open_device(conn, _opened)


def delete_finger(conn, finger: str, done) -> None:
    """Delete one enrolled finger (fprintd 1.92 and later)."""
    _claimed_call(conn, 'DeleteEnrolledFinger',
                  GLib.Variant('(s)', (finger,)), done)


def delete_all(conn, done) -> None:
    """Delete every finger this user enrolled."""
    _claimed_call(conn, 'DeleteEnrolledFingers2', None, done)


class _Operation:
    """Open, claim, subscribe and start; stop, release and unsubscribe once.

    ``on_event(event, value)`` is called on the main loop. Nothing is
    delivered after ``cancel()`` or after the final event."""

    _signal = ''

    def __init__(self, conn, on_event) -> None:
        self._conn = conn
        self._on_event = on_event
        self._path: str | None = None
        self._owner: str | None = None
        self._subs: list[int] = []
        self._claimed = False
        self._running = False
        self._over = False

    @property
    def active(self) -> bool:
        return not self._over

    def start(self) -> _Operation:
        open_device(self._conn, self._opened)
        return self

    def cancel(self) -> None:
        if self._over:
            return
        self._over = True
        self._teardown()

    # --- plumbing ---------------------------------------------------------

    def _emit(self, event, value=None) -> None:
        if not self._over:
            self._on_event(event, value)

    def _end(self, event, value=None) -> None:
        if self._over:
            return
        self._over = True
        self._teardown()
        self._on_event(event, value)

    def _teardown(self) -> None:
        for sub in self._subs:
            self._conn.signal_unsubscribe(sub)
        self._subs = []
        if self._path is None or not self._claimed:
            return
        path = self._path
        conn = self._conn
        if self._running:
            self._running = False
            _call(conn, path, DEVICE_IFACE, self._stop_method, None, None,
                  lambda _v, _e: _call(conn, path, DEVICE_IFACE, 'Release',
                                       None, None, lambda *_a: None))
        else:
            _call(conn, path, DEVICE_IFACE, 'Release', None, None,
                  lambda *_a: None)
        self._claimed = False

    def _opened(self, dev, kind) -> None:
        if self._over:
            return
        if dev is None:
            self._end('error', kind)
            return
        self._path, self._owner = dev
        try:
            self._subs.append(self._conn.signal_subscribe(
                self._owner, DEVICE_IFACE, self._signal, self._path, None,
                Gio.DBusSignalFlags.NONE, self._on_signal, None))
            self._subs.append(self._conn.signal_subscribe(
                _DBUS, _DBUS, 'NameOwnerChanged', '/org/freedesktop/DBus',
                BUS_NAME, Gio.DBusSignalFlags.NONE, self._on_owner, None))
        except Exception:
            self._end('error', 'failed')
            return
        _call(self._conn, self._path, DEVICE_IFACE, 'Claim',
              GLib.Variant('(s)', ('',)), None, self._on_claim,
              timeout=CLAIM_TIMEOUT_MS, interactive=True)

    def _on_claim(self, _value, err) -> None:
        if err is None:
            self._claimed = True
        if self._over:
            if err is None:
                self._claimed = False
                _call(self._conn, self._path, DEVICE_IFACE, 'Release', None,
                      None, lambda *_a: None)
            return
        if err is not None:
            self._end('error', error_kind(err))
            return
        self._claimed_ready()

    def _begin(self, method, args) -> None:
        def _started(_value, err):
            if self._over:
                return
            if err is not None:
                self._end('error', error_kind(err))
                return
            self._running = True
            self._emit('ready')

        _call(self._conn, self._path, DEVICE_IFACE, method, args, None,
              _started, timeout=CLAIM_TIMEOUT_MS, interactive=True)

    def _on_owner(self, _c, _s, _p, _i, _n, params, _u) -> None:
        try:
            _name, _old, new = params.unpack()
        except Exception:
            return
        if new != self._owner:
            self._claimed = False
            self._running = False
            self._end('error', 'lost')

    def _on_signal(self, _c, sender, path, _i, _n, params, _u) -> None:
        if self._over or sender != self._owner or path != self._path:
            return
        try:
            result, done = params.unpack()
        except Exception:
            return
        self._status(str(result), bool(done))

    # --- subclasses -------------------------------------------------------

    _stop_method = ''

    def _claimed_ready(self) -> None:
        raise NotImplementedError

    def _status(self, result: str, done: bool) -> None:
        raise NotImplementedError


class Verify(_Operation):
    """Events: ``ready``, ``retry`` (text), ``match``, ``no-match`` and
    ``error`` (kind: no-device, busy, denied, none, lost, failed...).

    After a ``no-match`` the device stays claimed and verification starts
    again when ``should_retry()`` is true; otherwise the operation ends."""

    _signal = 'VerifyStatus'
    _stop_method = 'VerifyStop'

    def __init__(self, conn, on_event, should_retry=None) -> None:
        super().__init__(conn, on_event)
        self._should_retry = should_retry or (lambda: False)

    def _claimed_ready(self) -> None:
        self._begin('VerifyStart', GLib.Variant('(s)', ('any',)))

    def _status(self, result: str, done: bool) -> None:
        if result == 'verify-match':
            self._end('match')
            return
        if result == 'verify-no-match':
            self._emit('no-match')
            if self._over:
                return
            if not self._should_retry():
                self._end('stopped')
                return
            self._restart()
            return
        if result == 'verify-disconnected':
            self._end('error', 'lost')
            return
        if done:
            self._end('error', 'failed')
            return
        text = retry_text(result)
        if text:
            self._emit('retry', text)

    def _restart(self) -> None:
        self._running = False

        def _stopped(_value, err):
            if self._over:
                return
            if err is not None:
                self._end('error', error_kind(err))
                return
            self._claimed_ready()

        _call(self._conn, self._path, DEVICE_IFACE, 'VerifyStop', None, None,
              _stopped)


class Enroll(_Operation):
    """Adds ``finger``. Events: ``ready`` (total stages, 0 when the device
    does not say), ``stage`` ((done, total)), ``retry`` (text) and the final
    ``done`` ((ok, reason)) or ``error`` (kind)."""

    _signal = 'EnrollStatus'
    _stop_method = 'EnrollStop'

    def __init__(self, conn, finger: str, on_event) -> None:
        super().__init__(conn, on_event)
        self._finger = finger
        self._total = 0
        self._done = 0

    @property
    def finger(self) -> str:
        return self._finger

    def _claimed_ready(self) -> None:
        def _have_stages(value, _err):
            if self._over:
                return
            try:
                self._total = max(0, int(value[0])) if value else 0
            except (TypeError, ValueError):
                self._total = 0
            self._begin('EnrollStart', GLib.Variant('(s)', (self._finger,)))

        _call(self._conn, self._path, _PROPS, 'Get',
              GLib.Variant('(ss)', (DEVICE_IFACE, 'num-enroll-stages')),
              '(v)', _have_stages)

    def _emit(self, event, value=None) -> None:
        if event == 'ready':
            value = self._total
        super()._emit(event, value)

    def _status(self, result: str, done: bool) -> None:
        finished, ok = enroll_final(result)
        if finished or done:
            self._end('done', (ok, result))
            return
        if result == 'enroll-stage-passed':
            self._done += 1
            if self._total and self._done > self._total:
                self._total = self._done
            self._emit('stage', (self._done, self._total))
            return
        text = retry_text(result)
        if text:
            self._emit('retry', text)


# --- phone rules ----------------------------------------------------------

FP_MAX_FAILS = 5
STRONG_AUTH_S = 72 * 3600

GATE_TEXT = {
    'boot': 'Enter your PIN after a restart',
    'fails': 'Too many attempts. Enter your PIN',
    'timeout': 'Enter your PIN to keep using your fingerprint',
}


def _boot_id() -> str:
    try:
        with open('/proc/sys/kernel/random/boot_id', encoding='ascii') as f:
            return f.read().strip()
    except OSError:
        return ''


def _gate_path() -> str:
    run = os.environ.get('XDG_RUNTIME_DIR') or ''
    if not run:
        return ''
    return os.path.join(run, 'xx-wm', 'fingerprint.json')


class FingerprintGate:
    """When the fingerprint may unlock: only after the PIN has been entered
    this boot, within ``STRONG_AUTH_S`` of it, and before ``FP_MAX_FAILS``
    misses in a row. The state survives a shell restart (a file in the
    runtime directory, tied to the boot id) and fails closed: a state it
    cannot read asks for the PIN."""

    def __init__(self, path: str | None = None, boot_id=None,
                 clock=time.time) -> None:
        self._path = _gate_path() if path is None else path
        self._boot_id = boot_id if boot_id is not None else _boot_id()
        self._clock = clock
        self._pin_at = 0.0
        self._fails = 0
        self._load()

    def _load(self) -> None:
        if not self._path or not self._boot_id:
            return
        try:
            with open(self._path, encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get('boot') != self._boot_id:
            return
        try:
            self._pin_at = float(data.get('pin_at') or 0.0)
            self._fails = max(0, int(data.get('fails') or 0))
        except (TypeError, ValueError):
            self._pin_at, self._fails = 0.0, 0

    def _save(self) -> None:
        if not self._path or not self._boot_id:
            return
        data = {'boot': self._boot_id, 'pin_at': self._pin_at,
                'fails': self._fails}
        tmp = self._path + '.tmp'
        try:
            os.makedirs(os.path.dirname(self._path), mode=0o700,
                        exist_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.replace(tmp, self._path)
        except OSError:
            pass

    @property
    def fails(self) -> int:
        return self._fails

    def allowed(self) -> tuple[bool, str]:
        """(True, '') or (False, 'boot' | 'fails' | 'timeout')."""
        if self._pin_at <= 0:
            return False, 'boot'
        now = self._clock()
        if now < self._pin_at or now - self._pin_at > STRONG_AUTH_S:
            return False, 'timeout'
        if self._fails >= FP_MAX_FAILS:
            return False, 'fails'
        return True, ''

    def note_pin(self) -> None:
        self._pin_at = self._clock()
        self._fails = 0
        self._save()

    def note_match(self) -> None:
        if self._fails:
            self._fails = 0
            self._save()

    def note_no_match(self) -> None:
        self._fails += 1
        self._save()


_SYSTEM_BUS = None


def system_bus(done) -> None:
    """``done(connection_or_None)``: the system bus, fetched asynchronously
    once and cached. XX_WM_NO_SENSOR_BUS=1 (set by the test suite, and
    inherited by its child processes) answers None: no fprintd and no
    proximity sensor."""
    global _SYSTEM_BUS
    if os.environ.get('XX_WM_NO_SENSOR_BUS'):
        done(None)
        return
    if _SYSTEM_BUS is not None and not _SYSTEM_BUS.is_closed():
        done(_SYSTEM_BUS)
        return

    def _got(_src, res):
        global _SYSTEM_BUS
        try:
            _SYSTEM_BUS = Gio.bus_get_finish(res)
        except GLib.Error:
            _SYSTEM_BUS = None
        done(_SYSTEM_BUS)

    Gio.bus_get(Gio.BusType.SYSTEM, None, _got)
