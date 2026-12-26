# SPDX-License-Identifier: MPL-2.0
"""A repeating timer that only runs while somebody can see the result.

A screen that redraws every second in a pocket keeps the CPU awake for
nothing. ``ShownTicker`` stops when its window is closed, on another
workspace or behind a dark screen, and catches up the moment it is shown
again.
"""

from __future__ import annotations

import traceback


def is_shown(widget) -> bool:
    """Mapped, and its window not suspended by the compositor."""
    if not widget.get_mapped():
        return False
    root = widget.get_root()
    suspended = getattr(root, 'is_suspended', None)  # GTK 4.12 and later
    return not (suspended is not None and suspended())


class ShownTicker:
    """Call ``tick`` every ``interval`` ms while ``widget`` is shown.

    ``interval`` and ``hidden`` are a number or a function returning one;
    0 means "nothing to do", and the timer stops. They are asked again
    after every tick and on ``sync()``, so call ``sync()`` when the answer
    may have changed. ``on_shown`` runs each time the widget comes into
    view (default: one tick). ``hidden`` is the pace while out of view,
    for the rare job that has to go on, such as locking.
    """

    def __init__(self, widget, tick, interval, hidden=0, on_shown=None,
                 glib=None) -> None:
        if glib is None:
            from gi.repository import GLib as glib
        self._glib = glib
        self._widget = widget
        self._tick = tick
        self._interval = interval
        self._hidden = hidden
        self._on_shown = on_shown or tick
        self._root = None
        self._source = 0
        self._ms = 0
        self.shown = False
        widget.connect('map', self._changed)
        widget.connect('unmap', self._changed)
        self._changed()

    def sync(self) -> None:
        """Start, stop or re-pace the timer to match what is needed now."""
        wanted = self._wanted()
        if wanted == self._ms:
            return
        self._disarm()
        self._arm(wanted)

    def _wanted(self) -> int:
        pace = self._interval if self.shown else self._hidden
        return max(0, int(pace() if callable(pace) else pace))

    def _arm(self, ms: int) -> None:
        self._ms = ms
        if ms:
            self._source = self._glib.timeout_add(ms, self._fire)

    def _disarm(self) -> None:
        if self._source:
            self._glib.source_remove(self._source)
        self._source = self._ms = 0

    def _changed(self, *_args) -> None:
        self._watch_root()
        shown = is_shown(self._widget)
        came_up = shown and not self.shown
        self.shown = shown
        if came_up:
            self._run(self._on_shown)
        self.sync()

    def _watch_root(self) -> None:
        # A page inside a window learns its window only once it is mapped.
        root = self._widget.get_root()
        if root is not None and root is not self._root:
            self._root = root
            root.connect('notify::suspended', self._changed)

    def _fire(self) -> bool:
        source = self._source
        self._run(self._tick)
        if self._source != source:
            return False  # the tick itself re-paced the timer
        wanted = self._wanted()
        if wanted == self._ms:
            return True
        self._source = 0
        self._arm(wanted)
        return False

    @staticmethod
    def _run(work) -> None:
        # One bad tick must not stop the clock.
        try:
            work()
        except Exception:
            traceback.print_exc()
