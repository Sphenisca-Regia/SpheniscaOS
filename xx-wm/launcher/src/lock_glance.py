# SPDX-License-Identifier: MPL-2.0 AND MIT
# The glance rules (cards newest first, the "N more from" line, the 12 px
# drag decision, the 35 % or flick card swipe, the 15 s return counted on the
# wall clock, the 400 ms wake guard) and the keypad laid out around an
# under-display fingerprint sensor are adapted from Omamobile
# (packages/omamobile-omarchy/patches 0023 and 0039, commit c6d2172):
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
"""Pure decisions for the lock screen's glance view (GTK-free).

The glance is what the lock opens on: time, date, a fresh weather reading,
the battery, the newest notifications as cards and the media controls. A
swipe up (or a typed digit) moves to the PIN view; the glance comes back
after ``GLANCE_RETURN_S`` without input, and at once when the screen goes
dark. Taps never unlock: a tap on a card opens it to more of its text, a
sideways swipe on a card dismisses that notification.
"""
from __future__ import annotations

import functools
from datetime import datetime

MAX_CARDS = 3
GLANCE_RETURN_S = 15.0
WAKE_TOUCH_GUARD_S = 0.4
DRAG_DECIDE_PX = 12.0
CARD_DISMISS_FRAC = 0.35
CARD_FLICK_SPEED = 1000.0

PRIVACY_MODES = ('summary', 'full', 'private', 'count', 'off')
PRIVATE_TEXT = 'Unlock to read'


class Card:
    """One notification as the glance shows it."""

    __slots__ = ('id', 'app', 'summary', 'body', 'age')

    def __init__(self, nid, app: str, summary: str, body: str,
                 age: str) -> None:
        self.id = nid
        self.app = app
        self.summary = summary
        self.body = body
        self.age = age

    def __repr__(self) -> str:
        return (f'Card({self.id!r}, {self.app!r}, {self.summary!r}, '
                f'{self.body!r}, {self.age!r})')


def age_text(timestamp, now: datetime) -> str:
    """'now', '5m', '3h' or '2d' since ``timestamp`` (a datetime); '' when
    there is none. A timestamp in the future reads as 'now'."""
    if not isinstance(timestamp, datetime):
        return ''
    try:
        seconds = (now - timestamp).total_seconds()
    except TypeError:
        return ''
    minutes = int(max(0.0, seconds) // 60)
    if minutes < 1:
        return 'now'
    if minutes < 60:
        return f'{minutes}m'
    if minutes < 48 * 60:
        return f'{minutes // 60}h'
    return f'{minutes // (24 * 60)}d'


def _entry(n) -> tuple:
    """(id, app, summary, body, timestamp) from a Notification-like object
    or an (app, summary) pair."""
    if isinstance(n, tuple):
        app = n[0] if len(n) > 0 else ''
        summary = n[1] if len(n) > 1 else ''
        return None, str(app or ''), str(summary or ''), '', None
    return (getattr(n, 'id', None), str(getattr(n, 'app_name', '') or ''),
            str(getattr(n, 'summary', '') or ''),
            str(getattr(n, 'body', '') or ''),
            getattr(n, 'timestamp', None))


def glance_cards(notifications, mode: str, dnd_active: bool,
                 now: datetime) -> tuple[list[Card], str]:
    """(cards, more_line) for the glance, newest first.

    ``mode`` is ``lock_screen_notifications``: summary (app and summary;
    a tap shows the whole summary), full (a tap also shows the body),
    private (the app name and "Unlock to read"), count (one line, no cards)
    or off. Do-not-disturb hides everything."""
    if dnd_active or mode == 'off' or not notifications:
        return [], ''
    rows = []
    for n in notifications:
        nid, app, summary, body, ts = _entry(n)
        app, summary, body = app.strip(), summary.strip(), body.strip()
        if not (app or summary or body):
            continue
        rows.append((nid, app or 'Notification', summary, body, ts))
    if not rows:
        return [], ''
    if mode == 'count':
        n = len(rows)
        return [], f'{n} notification{"s" if n != 1 else ""}'
    cards = []
    for nid, app, summary, body, ts in rows[:MAX_CARDS]:
        if mode == 'private':
            summary, body = PRIVATE_TEXT, ''
        elif mode != 'full':
            body = ''
        cards.append(Card(nid, app, summary or app, body, age_text(ts, now)))
    return cards, more_text([r[1] for r in rows[MAX_CARDS:]])


def more_text(apps: list[str]) -> str:
    """'5 more from Mail and Chat', '5 more from Mail, Chat and 2 others'."""
    if not apps:
        return ''
    names: list[str] = []
    for app in apps:
        if app and app not in names:
            names.append(app)
    n = len(apps)
    if not names:
        return f'{n} more'
    if len(names) <= 2:
        source = ' and '.join(names)
    else:
        rest = len(names) - 2
        source = (f'{names[0]}, {names[1]} and {rest} '
                  f'other{"s" if rest != 1 else ""}')
    return f'{n} more from {source}'


def drag_axis(dx: float, dy: float) -> str:
    """'' until the drag has moved DRAG_DECIDE_PX, then 'x' (mostly
    sideways) or 'y'."""
    if max(abs(dx), abs(dy)) < DRAG_DECIDE_PX:
        return ''
    return 'x' if abs(dx) > abs(dy) else 'y'


def card_swipe_dismisses(dx: float, velocity_x: float, width: float) -> bool:
    """A sideways card drag released past 35 % of its width, or flicked the
    same way it travelled, dismisses the notification."""
    if width <= 0:
        return False
    if abs(dx) >= CARD_DISMISS_FRAC * width:
        return True
    return (abs(velocity_x) >= CARD_FLICK_SPEED and dx * velocity_x > 0
            and abs(dx) >= DRAG_DECIDE_PX)


def glance_return_due(since: float, now: float) -> bool:
    """Whether the PIN view, idle since wall-clock ``since``, goes back to
    the glance. A clock that went backwards counts as due."""
    return now < since or now - since >= GLANCE_RETURN_S


def in_wake_guard(woke_at: float, now: float) -> bool:
    """A touch this soon after a wake only finishes waking the screen."""
    return 0.0 <= now - woke_at < WAKE_TOUCH_GUARD_S


# --- the under-display sensor --------------------------------------------

# Where an under-display sensor sits, as fractions of the portrait panel:
# centre x, centre y and radius (of the panel width). Board values are
# assumed from photos until measured on the phone (todo.md on-device list).
BOARD_SENSORS = {
    'google,caiman': (0.5, 0.83, 0.06),
    'google,tokay': (0.5, 0.83, 0.06),
    'google,komodo': (0.5, 0.83, 0.06),
}


@functools.cache
def _board_compatible() -> tuple[str, ...]:
    """The device-tree board names, read once (they never change)."""
    try:
        with open('/proc/device-tree/compatible', 'rb') as f:
            raw = f.read()
    except OSError:
        return ()
    return tuple(c.decode('ascii', 'replace') for c in raw.split(b'\0') if c)


def sensor_spot(value, compatible=None):
    """The configured ``fingerprint_sensor`` -> (x, y, r) fractions, or
    None when the phone has no sensor under the screen.

    ``None`` (the default) uses the board table; ``"none"`` turns the
    placement off; ``{"x": .5, "y": .83, "r": .06}`` sets it."""
    if isinstance(value, str) and value.strip().lower() == 'none':
        return None
    if isinstance(value, dict):
        try:
            x = float(value.get('x'))
            y = float(value.get('y'))
            r = float(value.get('r', 0.06))
        except (TypeError, ValueError):
            return None
        if 0.0 < x < 1.0 and 0.0 < y < 1.0 and 0.0 < r < 0.5:
            return x, y, r
        return None
    if value is not None:
        return None
    for board in (_board_compatible() if compatible is None else compatible):
        if board in BOARD_SENSORS:
            return BOARD_SENSORS[board]
    return None


def sensor_px(spot, width: float, height: float):
    """The sensor in surface pixels (cx, cy, r), or None when it cannot be
    placed: no sensor, a landscape surface, or a sensor in the upper half
    (the keypad then keeps its normal place)."""
    if spot is None or width <= 0 or height <= 0 or width > height:
        return None
    x, y, r = spot
    if y <= 0.5:
        return None
    return x * width, y * height, r * width


SENSOR_GAP_PX = 16


def keypad_area_height(height: float, sensor) -> float:
    """The height the PIN view may use above the sensor (the whole height
    without one): the keypad ends a gap above the sensor's top edge."""
    if sensor is None:
        return height
    _cx, cy, r = sensor
    return max(0.0, cy - r - SENSOR_GAP_PX)
