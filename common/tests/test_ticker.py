# SPDX-License-Identifier: MPL-2.0
"""ShownTicker runs only while its widget can be seen."""

from __future__ import annotations

from xx_ui.ticker import ShownTicker


class FakeGLib:
    def __init__(self):
        self.sources = {}
        self._next = 0

    def timeout_add(self, ms, callback):
        self._next += 1
        self.sources[self._next] = (ms, callback)
        return self._next

    def source_remove(self, source):
        del self.sources[source]

    def fire(self):
        for source, (_ms, callback) in list(self.sources.items()):
            if not callback():
                self.sources.pop(source, None)

    def paces(self):
        return [ms for ms, _callback in self.sources.values()]


class FakeWindow:
    def __init__(self, mapped=False):
        self.mapped, self.suspended, self.handlers = mapped, False, {}

    def connect(self, signal, handler):
        self.handlers.setdefault(signal, []).append(handler)

    def emit(self, signal):
        for handler in self.handlers.get(signal, []):
            handler(self)

    def get_mapped(self):
        return self.mapped

    def get_root(self):
        return self

    def is_suspended(self):
        return self.suspended

    def show(self, mapped):
        self.mapped = mapped
        self.emit('map' if mapped else 'unmap')

    def suspend(self, suspended):
        self.suspended = suspended
        self.emit('notify::suspended')


def test_runs_only_while_mapped_and_not_suspended():
    glib, window, ticks = FakeGLib(), FakeWindow(), []
    ShownTicker(window, lambda: ticks.append(1), 1000, glib=glib)
    assert glib.paces() == [] and ticks == []
    window.show(True)
    assert glib.paces() == [1000] and len(ticks) == 1
    glib.fire()
    assert glib.paces() == [1000] and len(ticks) == 2
    window.suspend(True)
    assert glib.paces() == []
    window.suspend(False)
    assert glib.paces() == [1000] and len(ticks) == 3
    window.show(False)
    assert glib.paces() == []


def test_pace_follows_the_need_and_zero_stops():
    glib, window, pace = FakeGLib(), FakeWindow(mapped=True), [500]
    ticker = ShownTicker(window, lambda: None, lambda: pace[0], glib=glib)
    assert glib.paces() == [500]
    pace[0] = 0
    glib.fire()
    assert glib.paces() == []
    pace[0] = 1000
    ticker.sync()
    assert glib.paces() == [1000]
    ticker.sync()
    assert len(glib.sources) == 1


def test_sync_inside_a_tick_leaves_one_timer():
    glib, window, pace = FakeGLib(), FakeWindow(mapped=True), [500]
    holder = []

    def tick():
        pace[0] = 700
        if holder:
            holder[0].sync()

    holder.append(ShownTicker(window, tick, lambda: pace[0], glib=glib))
    pace[0] = 500
    holder[0].sync()
    glib.fire()
    assert glib.paces() == [700]


def test_hidden_pace_and_on_shown():
    glib, window, seen = FakeGLib(), FakeWindow(mapped=True), []
    ShownTicker(window, lambda: seen.append('tick'), 1000, hidden=5000,
                on_shown=lambda: seen.append('shown'), glib=glib)
    assert seen == ['shown']
    window.suspend(True)
    assert glib.paces() == [5000]
    glib.fire()
    assert seen == ['shown', 'tick']


def test_a_failing_tick_keeps_the_timer(capsys):
    glib, window = FakeGLib(), FakeWindow(mapped=True)
    ShownTicker(window, lambda: 1 / 0, 1000, glib=glib)
    glib.fire()
    assert glib.paces() == [1000]
    assert 'ZeroDivisionError' in capsys.readouterr().err
