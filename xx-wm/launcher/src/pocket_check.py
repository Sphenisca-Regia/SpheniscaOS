# SPDX-License-Identifier: MPL-2.0
"""One proximity reading for double tap to wake: is the phone in a pocket?

The panel firmware already filters most pocket brushes, but cloth pressed on
glass can still read as a double tap. Before a double tap lights the screen,
the shell claims the proximity sensor from iio-sensor-proxy, gives the driver
a moment to take a fresh reading, reads ``ProximityNear`` and releases the
claim. The sensor is only powered for that moment.

``check(done)`` always calls ``done`` exactly once, on the main loop, with
True (covered: stay dark), False (clear) or None (no sensor, no service, an
error or a timeout). Callers wake on anything but True: a phone that cannot
answer must still wake.

Nothing here blocks: the bus is fetched asynchronously and every call has a
timeout.
"""
from __future__ import annotations

from gi.repository import Gio, GLib

import fprint_client
from shell_log import log_exc

BUS_NAME = 'net.hadess.SensorProxy'
PATH = '/net/hadess/SensorProxy'
IFACE = 'net.hadess.SensorProxy'
_PROPS = 'org.freedesktop.DBus.Properties'

CALL_TIMEOUT_MS = 1_000
# Time for the driver to report a reading after the claim powers it up.
SETTLE_MS = 200


class PocketCheck:
    """Single-reading proximity check. ``get_bus(done)`` is a seam for
    tests (a private bus); the shell uses the cached system bus."""

    def __init__(self, get_bus=None, settle_ms: int = SETTLE_MS) -> None:
        self._get_bus = get_bus or fprint_client.system_bus
        self._settle_ms = settle_ms

    def __call__(self, done) -> None:
        self.check(done)

    def check(self, done) -> None:
        state = {'finished': False, 'claimed': False, 'conn': None}

        def _finish(near):
            if state['finished']:
                return
            state['finished'] = True
            conn = state['conn']
            if state['claimed'] and conn is not None:
                try:
                    conn.call(BUS_NAME, PATH, IFACE, 'ReleaseProximity',
                              None, None, Gio.DBusCallFlags.NONE,
                              CALL_TIMEOUT_MS, None, None)
                except GLib.Error:
                    log_exc('pocket_check: ReleaseProximity')
            try:
                done(near)
            except Exception:
                log_exc('pocket_check: done')

        def _have_props(conn, res):
            try:
                props = conn.call_finish(res).unpack()[0]
            except GLib.Error:
                _finish(None)
                return
            if not props.get('HasProximity', False):
                _finish(None)
                return
            near = props.get('ProximityNear')
            _finish(bool(near) if near is not None else None)

        def _read():
            conn = state['conn']
            try:
                conn.call(BUS_NAME, PATH, _PROPS, 'GetAll',
                          GLib.Variant('(s)', (IFACE,)),
                          GLib.VariantType.new('(a{sv})'),
                          Gio.DBusCallFlags.NONE, CALL_TIMEOUT_MS, None,
                          _have_props)
            except GLib.Error:
                _finish(None)
            return GLib.SOURCE_REMOVE

        def _claimed(conn, res):
            try:
                conn.call_finish(res)
            except GLib.Error:
                _finish(None)
                return
            state['claimed'] = True
            GLib.timeout_add(self._settle_ms, _read)

        def _got_bus(conn):
            if conn is None:
                _finish(None)
                return
            state['conn'] = conn
            try:
                conn.call(BUS_NAME, PATH, IFACE, 'ClaimProximity', None, None,
                          Gio.DBusCallFlags.NO_AUTO_START, CALL_TIMEOUT_MS,
                          None, _claimed)
            except GLib.Error:
                _finish(None)

        try:
            self._get_bus(_got_bus)
        except Exception:
            log_exc('pocket_check: get_bus')
            _finish(None)
