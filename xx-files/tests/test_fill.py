# SPDX-License-Identifier: MPL-2.0
"""A big folder shows its first screenful at once, the rest while idle."""
from types import SimpleNamespace

from xx_files.main import FILL_FIRST, FILL_STEP, FilesWindow


class Place:
    def __init__(self, value=0.0):
        self.value = value

    def get_value(self):
        return self.value

    def set_value(self, value):
        self.value = value


def make(place, filled=None):
    idle = []
    area = SimpleNamespace(get_vadjustment=lambda: place)
    win = SimpleNamespace(
        _GLib=SimpleNamespace(idle_add=lambda fn: idle.append(fn) or 7),
        _add_cell=None, scroll=area, grid_scroll=area, cwd="/big",
        settings=SimpleNamespace(view="list"), _filled=filled,
        _alive=True, _fill_id=0)
    return win, idle


def test_rows_arrive_in_order_and_the_idle_work_ends():
    win, idle = make(Place())
    items, rows = list(range(FILL_FIRST + FILL_STEP + 5)), []
    FilesWindow._fill(win, items, rows.append)
    assert rows == items[:FILL_FIRST] and win._fill_id == 7
    turns = 1
    while idle[0]():
        turns += 1
    assert rows == items and turns == 2 and win._fill_id == 0


def test_a_small_folder_needs_no_idle_work():
    win, idle = make(Place())
    rows = []
    FilesWindow._fill(win, [1, 2, 3], rows.append)
    assert rows == [1, 2, 3] and not idle


def test_a_redraw_while_scrolled_keeps_its_place():
    place = Place(900.0)
    win, idle = make(place, filled=("/big", "list"))
    items, rows = list(range(500)), []
    FilesWindow._fill(win, items, rows.append)
    assert rows == items and not idle and place.value == 900.0


def test_another_folder_starts_at_the_top():
    place = Place(900.0)
    win, idle = make(place, filled=("/other", "list"))
    rows = []
    FilesWindow._fill(win, list(range(500)), rows.append)
    assert place.value == 0 and len(rows) == FILL_FIRST and idle


def test_a_closed_window_stops_filling():
    win, idle = make(Place())
    rows = []
    FilesWindow._fill(win, list(range(500)), rows.append)
    win._alive = False
    assert idle[0]() is False and len(rows) == FILL_FIRST
