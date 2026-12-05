# SPDX-License-Identifier: MPL-2.0 AND MIT
#
# The tile layout rules, the swipe outcome and the touch thresholds are
# adapted from a quick-settings shade released under the MIT licence
# (see xx-wm/THIRD_PARTY.md):
#
#   Copyright (c) 2026 Derek Ross
#
#   Permission is hereby granted, free of charge, to any person obtaining a
#   copy of this software and associated documentation files (the
#   "Software"), to deal in the Software without restriction, including
#   without limitation the rights to use, copy, modify, merge, publish,
#   distribute, sublicense, and/or sell copies of the Software, and to
#   permit persons to whom the Software is furnished to do so, subject to
#   the following conditions:
#
#   The above copyright notice and this permission notice shall be included
#   in all copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
#   OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
#   MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
#   IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
#   CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
#   TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
#   SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
#
# XX-WM's own parts (the catalogue, glyphs, config handling) are MPL-2.0.
"""The shade's quick-tile model: pure data and rules, no GTK.

Which tiles the sheet shows and in what order lives in the config key
``quick_tiles`` (a list of tile keys); ``quick_tiles_page_size`` is how
many tiles one page of the expanded sheet holds. The first ``QUICK_COUNT``
tiles are the collapsed row. Unknown keys and duplicates are dropped; a
value that is not a list means the default layout; an empty list stays
empty (edit mode lets the user remove every tile).

Glyphs are Nerd Font code points drawn as text in the configured font: no
icon files.
"""
from __future__ import annotations

import json
import math
import re
from typing import NamedTuple


class TileInfo(NamedTuple):
    key: str
    title: str
    glyph_on: str
    glyph_off: str
    # True when a tap on the chevron opens a detail panel inside the shade
    # (Wi-Fi, Bluetooth); False when it opens the matching Settings page.
    panel: bool = False


def _g(code: int) -> str:
    return chr(code)


# Every tile XX-WM knows, in the order "Add tiles" lists them.
CATALOG: tuple[TileInfo, ...] = (
    TileInfo('wifi', 'Wi-Fi', _g(0xF0928), _g(0xF092D), True),
    TileInfo('bt', 'Bluetooth', _g(0xF00AF), _g(0xF00B2), True),
    TileInfo('data', 'Mobile data', _g(0xF08BE), _g(0xF0783)),
    TileInfo('airplane', 'Airplane mode', _g(0xF001D), _g(0xF001E)),
    TileInfo('torch', 'Torch', _g(0xF0244), _g(0xF0244)),
    TileInfo('dnd', 'Do not disturb', _g(0xF009B), _g(0xF009A)),
    TileInfo('focus', 'Focus', _g(0xF04FE), _g(0xF04FE)),
    TileInfo('nope', 'Nope', _g(0xF073A), _g(0xF073A)),
    TileInfo('saver', 'Battery saver', _g(0xF0083), _g(0xF0079)),
    TileInfo('caffeine', 'Caffeine', _g(0xF0176), _g(0xF0176)),
    TileInfo('record', 'Screen record', _g(0xF044A), _g(0xF044A)),
    TileInfo('captions', 'Captions', _g(0xF015E), _g(0xF015E)),
    TileInfo('auto_br', 'Auto brightness', _g(0xF00E1), _g(0xF00E1)),
    TileInfo('location', 'Location', _g(0xF034E), _g(0xF0350)),
    TileInfo('hotspot', 'Hotspot', _g(0xF0002), _g(0xF0002)),
    TileInfo('night', 'Night light', _g(0xF0594), _g(0xF0594)),
    TileInfo('tailscale', 'Tailnet', _g(0xF0317), _g(0xF0317)),
)

_BY_KEY = {t.key: t for t in CATALOG}

# The built-in order before tiles were configurable (tier 1, then tier 2),
# so the silent migration leaves an existing sheet looking the same.
DEFAULT_LAYOUT: tuple[str, ...] = (
    'wifi', 'bt', 'data', 'airplane',
    'torch', 'dnd', 'focus', 'nope',
    'saver', 'caffeine', 'record', 'captions',
    'auto_br', 'location', 'hotspot', 'night', 'tailscale',
)

QUICK_COUNT = 4
PAGE_SIZE = 8
MIN_PAGE_SIZE = 2
MAX_PAGE_SIZE = 12

# Other glyphs the sheet draws.
GLYPH_CHEVRON = _g(0xF0142)
GLYPH_EDIT = _g(0xF03EB)
GLYPH_SETTINGS = _g(0xF0493)
GLYPH_BRIGHTNESS = _g(0xF00E0)
GLYPH_VOLUME = _g(0xF057E)
GLYPH_MUTED = _g(0xF075F)
GLYPH_EXPAND = _g(0xF0140)
GLYPH_COLLAPSE = _g(0xF0143)
GLYPH_CLOSE = _g(0xF0156)
GLYPH_BT_CONNECTED = _g(0xF00B1)
GLYPH_WARNING = _g(0xF0026)
DATA_BARS = (_g(0xF08BF), _g(0xF08BC), _g(0xF08BD), _g(0xF08BE))
WIFI_BARS = (_g(0xF092F), _g(0xF091F), _g(0xF0922), _g(0xF0925), _g(0xF0928))

# Touch thresholds, in logical pixels and milliseconds.
PULL_EXPAND_PX = 40          # drag the open sheet down this far to expand it
CLOSE_DRAG_PX = 60           # drag it up this far (on release) to close it
CLOSE_FLING_PX_S = 900       # or flick it up at least this fast
ROW_DRAG_PX = 12             # a row swipe starts only past this, so taps tap
ROW_DISMISS_FRACTION = 0.35  # a row swiped this far across goes away
ROW_FLING_FRACTION = 0.10    # a flick dismisses once it has moved this far
ROW_FLING_PX_S = 900
PAGE_FLING_PX_S = 300        # a page swipe this fast turns the page
PAGE_FLING_MIN_PX = 8
PAGE_TURN_FRACTION = 0.5     # or past half the page width
LONG_PRESS_MS = 450          # hold a tile for its detail panel / settings
EDIT_HOLD_MS = 350           # hold a tile in edit mode to lift it
CONFIRM_MS = 4000            # "Reset?" / "Clear all?" wait this long
REVEAL_MS = 220
FLY_OFF_MS = 140
SPRING_BACK_MS = 200

# Status lines for a tile whose hardware or service is missing. The tile
# stays on the sheet, greyed, with this as its state line, so the sheet
# says why rather than hiding the tile.
UNAVAILABLE = {
    'wifi': 'No Wi-Fi radio',
    'bt': 'No adapter',
    'data': 'No modem',
    'airplane': 'No radios',
    'torch': 'No flash LED',
    'saver': 'No power profiles',
    'auto_br': 'No sensor',
    'location': 'Unavailable',
    'hotspot': 'No Wi-Fi radio',
    'night': 'Not installed',
    'record': 'Not installed',
    'captions': 'Not installed',
    'tailscale': 'Not installed',
}

# Tiles that hide (from the sheet and from "Add tiles") when their software
# is missing, rather than greying: installing them is a choice, not a fault.
HIDE_WHEN_MISSING = frozenset({'record', 'captions', 'tailscale', 'night'})


def known(key) -> bool:
    return isinstance(key, str) and key in _BY_KEY


def info(key: str) -> TileInfo | None:
    return _BY_KEY.get(key)


def title(key: str) -> str:
    t = _BY_KEY.get(key)
    return t.title if t else str(key)


# What a narrow wide tile says when the catalogue title would not fit
# (half a 360 px screen, glyph and chevron included). The full title stays
# in the tooltip, the chevron's label and the edit grid.
SHORT_TITLES = {
    'bt': 'Bluetooth',
    'data': 'Data',
    'airplane': 'Airplane',
    'dnd': 'DND',
    'saver': 'Saver',
    'record': 'Record',
    'auto_br': 'Auto',
    'night': 'Night',
}


def short_title(key: str) -> str:
    """The title a tile shows on the sheet (SHORT_TITLES, else title)."""
    return SHORT_TITLES.get(key) or title(key)


def defaults() -> list[str]:
    return list(DEFAULT_LAYOUT)


def sanitize(layout) -> list[str]:
    """Known keys only, each once, in the given order. Anything that is
    not a list or tuple gives the default; an empty list stays empty."""
    if not isinstance(layout, (list, tuple)):
        return defaults()
    seen: set[str] = set()
    out: list[str] = []
    for key in layout:
        if not known(key) or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


_LIST_RE = re.compile(r'^[a-z_, -]*$')


def parse_list(text) -> list[str] | None:
    """A layout from text: a JSON array, or keys separated by spaces or
    commas. None for anything else (so ``wifi; rm`` is refused)."""
    value = '' if text is None else str(text).strip()
    if value.startswith('['):
        try:
            data = json.loads(value)
        except ValueError:
            return None
        return sanitize(data) if isinstance(data, list) else None
    if not value or not _LIST_RE.match(value):
        return None
    return sanitize([p for p in re.split(r'[\s,]+', value) if p])


def page_size(value) -> int:
    """The configured page size, clamped; anything invalid is PAGE_SIZE."""
    if isinstance(value, bool) or not isinstance(value, int):
        return PAGE_SIZE
    return max(MIN_PAGE_SIZE, min(MAX_PAGE_SIZE, value))


def available(layout, hidden=()) -> list[str]:
    """Catalogue order, minus the tiles shown and those hidden because
    their software is missing."""
    shown = set(sanitize(layout)) | set(hidden)
    return [t.key for t in CATALOG if t.key not in shown]


def move(layout, src: int, dst: int) -> list[str]:
    """Move the tile at ``src`` so it ends up at ``dst``; ``dst`` clamps, an
    out-of-range ``src`` leaves the layout as it was."""
    items = sanitize(layout)
    if not isinstance(src, int) or src < 0 or src >= len(items):
        return items
    dst = max(0, min(len(items) - 1, int(dst)))
    item = items.pop(src)
    items.insert(dst, item)
    return items


def add(layout, key: str, at: int | None = None) -> list[str]:
    items = sanitize(layout)
    if not known(key) or key in items:
        return items
    if isinstance(at, int) and not isinstance(at, bool) and 0 <= at <= len(items):
        items.insert(at, key)
    else:
        items.append(key)
    return items


def remove(layout, key: str) -> list[str]:
    return [k for k in sanitize(layout) if k != key]


def is_default(layout) -> bool:
    return sanitize(layout) == list(DEFAULT_LAYOUT)


def visible(layout, hidden=()) -> list[str]:
    """The layout less the tiles hidden for missing software."""
    gone = set(hidden)
    return [k for k in sanitize(layout) if k not in gone]


def quick_row(layout, count: int = QUICK_COUNT) -> list[str]:
    return sanitize(layout)[:max(0, count)]


def pages(layout, size: int = PAGE_SIZE) -> list[list[str]]:
    """The expanded sheet's pages; always at least one, so an empty layout
    still has a page for the "no tiles" hint."""
    per = max(1, int(size or PAGE_SIZE))
    items = sanitize(layout)
    out = [items[i:i + per] for i in range(0, len(items), per)]
    return out or [[]]


def page_dots(count: int, current: int) -> str:
    """The page indicator as text: one dot per page, the current one full."""
    if count <= 1:
        return ''
    current = max(0, min(count - 1, current))
    return ' '.join('●' if i == current else '○' for i in range(count))


def columns_for_width(width: int) -> int:
    """Tile columns for a sheet ``width`` px wide: two on a phone, up to
    four on a wide screen."""
    try:
        return max(2, min(4, int(width) // 180))
    except (TypeError, ValueError):
        return 2


def index_at(x: float, y: float, columns: int, cell_w: float, cell_h: float,
             count: int) -> int:
    """The grid slot under (x, y), clamped to the tiles there are; -1 for
    an empty grid. Used to drop a lifted tile in edit mode."""
    if count <= 0 or columns <= 0 or cell_w <= 0 or cell_h <= 0:
        return -1
    col = max(0, min(columns - 1, int(x // cell_w)))
    row = max(0, int(y // cell_h))
    return max(0, min(count - 1, row * columns + col))


def data_glyph(available_: bool, enabled: bool, signal) -> str:
    """Mobile data glyph: signal bars, crossed out with no modem, data off
    or no network (signal None or negative)."""
    try:
        strength = int(signal)
    except (TypeError, ValueError):
        strength = -1
    if not available_ or not enabled or strength < 0:
        return _g(0xF0783)
    strength = min(100, strength)
    return DATA_BARS[max(0, min(3, int(strength // 25.01)))]


def wifi_bars(signal) -> str:
    """Wi-Fi glyph for a 0-100 signal: ceil(p/20)-1, so 1-20 is one bar."""
    try:
        p = max(0, min(100, int(signal)))
    except (TypeError, ValueError):
        p = 0
    return WIFI_BARS[max(0, math.ceil(p / 20) - 1)]


def tile_glyph(key: str, active: bool | None, detail: str = '') -> str:
    t = _BY_KEY.get(key)
    if t is None:
        return ''
    if key == 'bt' and active and detail:
        return GLYPH_BT_CONNECTED
    return t.glyph_on if active else t.glyph_off


def state_line(key: str, active: bool | None, detail: str = '',
               unavailable: bool = False, working: bool = False,
               turning_on: bool | None = None) -> str:
    """The muted line under a tile's title."""
    if unavailable:
        return UNAVAILABLE.get(key, 'Unavailable')
    if working:
        if turning_on is True:
            return 'Turning on…'
        if turning_on is False:
            return 'Turning off…'
        return '…'
    if key == 'tailscale' and detail:
        return detail
    if active is None:
        return '…'
    if not active:
        return 'Off'
    if key in ('wifi', 'bt', 'nope', 'data') and detail:
        return detail
    if key == 'wifi' or key == 'bt':
        return 'Not connected'
    if key == 'caffeine':
        return 'Screen stays on'
    return 'On'


def swipe_outcome(offset: float, velocity: float, width: float,
                  fling: float = ROW_FLING_PX_S) -> int:
    """How a sideways swipe on a notification row ends: -1 or 1 to fly
    off that side and dismiss it, 0 to spring back. Past 35% of the width,
    or a flick the same way at ``fling`` px/s once it has moved a tenth."""
    try:
        w, x, v = float(width), float(offset), float(velocity or 0)
    except (TypeError, ValueError):
        return 0
    if not w > 0 or not math.isfinite(x) or x == 0:
        return 0
    dist = abs(x)
    flung = v * x > 0 and abs(v) >= fling and dist >= w * ROW_FLING_FRACTION
    if dist >= w * ROW_DISMISS_FRACTION or flung:
        return -1 if x < 0 else 1
    return 0


def row_opacity(offset: float, width: float) -> float:
    """A swiped row fades as it goes: 1 at rest, 0.4 a full width away."""
    if not width or width <= 0:
        return 1.0
    return 1.0 - 0.6 * min(1.0, abs(offset) / width)


def sheet_release(dy: float, velocity_y: float) -> str:
    """What releasing a vertical drag on the open sheet does: 'close' when
    dragged up past CLOSE_DRAG_PX or flicked up fast, 'expand' when dragged
    down past PULL_EXPAND_PX, else 'stay'."""
    if dy <= -CLOSE_DRAG_PX or velocity_y <= -CLOSE_FLING_PX_S:
        return 'close'
    if dy >= PULL_EXPAND_PX:
        return 'expand'
    return 'stay'


def page_release(dx: float, velocity_x: float, width: float, page: int,
                 count: int) -> int:
    """The page a horizontal swipe on the tile pages settles on."""
    target = page
    if abs(velocity_x) >= PAGE_FLING_PX_S and abs(dx) >= PAGE_FLING_MIN_PX:
        target = page + (1 if velocity_x < 0 else -1)
    elif width > 0 and abs(dx) >= width * PAGE_TURN_FRACTION:
        target = page + (1 if dx < 0 else -1)
    return max(0, min(max(0, count - 1), target))


def slider_text(percent) -> str:
    try:
        return f'{max(0, min(100, int(round(percent))))}%'
    except (TypeError, ValueError):
        return ''


# --- the media card --------------------------------------------------------
# Which player the card may show and the time line under it. MPRIS status
# strings (PlaybackStatus) and microseconds (mpris:length, Position).

MEDIA_SHOWN = ('Playing', 'Paused')
_PROXY_PLAYERS = ('playerctld',)


def media_card_shows(status: str) -> bool:
    """The card is for a player that is playing or paused; a stopped one
    is left out (the hardware media keys still reach it)."""
    return status in MEDIA_SHOWN


def is_proxy_player(bus_name: str, desktop_entry: str = '') -> bool:
    """playerctld repeats another player, so it ranks after real ones."""
    name = (bus_name or '').lower()
    entry = (desktop_entry or '').lower()
    return any(p in name or entry == p for p in _PROXY_PLAYERS)


def media_time_text(seconds) -> str:
    """m:ss, or h:mm:ss from an hour."""
    try:
        s = max(0, int(float(seconds)))
    except (TypeError, ValueError, OverflowError):
        s = 0
    h, rest = divmod(s, 3600)
    m, r = divmod(rest, 60)
    if h:
        return f'{h}:{m:02d}:{r:02d}'
    return f'{m}:{r:02d}'


def media_timeline_text(position_us, length_us) -> str:
    """'1:23 / 4:56' while both are known; '' otherwise."""
    try:
        length = float(length_us)
        position = float(position_us)
    except (TypeError, ValueError):
        return ''
    if not (length > 0) or not math.isfinite(length) \
            or not math.isfinite(position):
        return ''
    position = max(0.0, min(length, position))
    return (f'{media_time_text(position / 1e6)} / '
            f'{media_time_text(length / 1e6)}')


class DragVelocity:
    """The speed of a drag from its last few updates, for GestureDrag
    (which reports offsets only). ``now`` is seconds, monotonic."""

    WINDOW_S = 0.1

    def __init__(self) -> None:
        self._points: list[tuple[float, float]] = []

    def reset(self) -> None:
        self._points.clear()

    def add(self, offset: float, now: float) -> None:
        self._points.append((float(now), float(offset)))
        cutoff = float(now) - self.WINDOW_S
        while len(self._points) > 2 and self._points[0][0] < cutoff:
            self._points.pop(0)

    def velocity(self) -> float:
        """px/s over the window; 0 with fewer than two points."""
        if len(self._points) < 2:
            return 0.0
        (t0, x0), (t1, x1) = self._points[0], self._points[-1]
        if t1 <= t0:
            return 0.0
        return (x1 - x0) / (t1 - t0)
