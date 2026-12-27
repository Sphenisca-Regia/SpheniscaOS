# SPDX-License-Identifier: MPL-2.0
"""Decline a call with a text, sent by the TxxT daemon.

The answer screen offers a few fixed replies. The text goes out through
``io.piercingxx.TxxT1.Send`` on the session bus, so it is stored in the
thread, and retried, like any other text. Nothing here blocks: the bus
connection and the call are both async.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from shell_log import get_logger, log_exc

OBJECT_PATH = '/io/piercingxx/TxxT/Daemon'
INTERFACE = 'io.piercingxx.TxxT1'

#: The daemon answers after its first try at the modem, which can take a
#: while on a weak signal.
SEND_TIMEOUT_MS = 120_000

#: Fixed texts only: the screen also shows over the lock.
REPLIES = (
    "Can't talk now. I'll call you back.",
    "Can't talk now. Text me?",
    "I'm on my way.",
)

SENT = 'sent'
FAILED = 'failed'
#: The daemon did not answer in time: the text may still have gone out.
UNKNOWN = 'unknown'

REPLY_NOTIF_ID = 999907

_NUMBER_RE = re.compile(r'\+?[0-9(][0-9 ().\-]*')


def can_text(number) -> bool:
    """True for a number a text can go back to; a withheld caller and a
    name in place of a number have none."""
    raw = number.strip() if isinstance(number, str) else ''
    return (_NUMBER_RE.fullmatch(raw) is not None
            and sum(c.isdigit() for c in raw) >= 3)


def available() -> bool:
    """True when TxxT's daemon runs or the bus can start it."""
    from modem_monitor import (
        TXXT_BUS_NAME, bus_name_activatable, bus_name_has_owner)
    return bus_name_has_owner(TXXT_BUS_NAME) or bus_name_activatable(
        TXXT_BUS_NAME)


def failure_text(status: str) -> tuple[str, str] | None:
    """(summary, body) of the notice for a send result; None when sent."""
    if status == SENT:
        return None
    if status == UNKNOWN:
        return ('Reply may not have been sent',
                'Messages did not answer. Check the conversation.')
    return 'Reply not sent', 'Send it from Messages instead.'


def _status_of(err, gio) -> str:
    """No answer (timeout, or the daemon went away mid-call) leaves the
    outcome open; any other error means the text was not taken."""
    try:
        if err.matches(gio.io_error_quark(), gio.IOErrorEnum.TIMED_OUT):
            return UNKNOWN
        for code in (gio.DBusError.NO_REPLY, gio.DBusError.TIMEOUT,
                     gio.DBusError.TIMED_OUT):
            if err.matches(gio.dbus_error_quark(), code):
                return UNKNOWN
    except Exception:
        log_exc('call_reply._status_of: err.matches')
    return FAILED


def send_text(number: str, body: str, on_done: Callable[[str], None],
              bus=None, gio=None, glib=None,
              timeout_ms: int = SEND_TIMEOUT_MS) -> None:
    """Send ``body`` to ``number``. ``on_done(status)`` fires exactly once
    on the main loop, or at once when the call cannot be made."""
    from modem_monitor import TXXT_BUS_NAME
    if gio is None or glib is None:
        from gi.repository import Gio, GLib
        gio, glib = gio or Gio, glib or GLib

    def _fail(err) -> None:
        # The number and the text stay out of the log.
        get_logger('call_reply').warning('reply not sent: %s', err)
        on_done(_status_of(err, gio))

    def _on_called(conn, result) -> None:
        try:
            conn.call_finish(result)
        except Exception as err:
            _fail(err)
            return
        on_done(SENT)

    def _call(conn) -> None:
        try:
            conn.call(
                TXXT_BUS_NAME, OBJECT_PATH, INTERFACE, 'Send',
                glib.Variant('(ss)', (number.strip(), body)),
                glib.VariantType.new('(x)'),
                gio.DBusCallFlags.NONE, timeout_ms, None, _on_called)
        except Exception as err:
            _fail(err)

    def _on_bus(_source, result) -> None:
        try:
            conn = gio.bus_get_finish(result)
        except Exception as err:
            _fail(err)
            return
        _call(conn)

    if bus is not None:
        _call(bus)
        return
    try:
        gio.bus_get(gio.BusType.SESSION, None, _on_bus)
    except Exception as err:
        _fail(err)
