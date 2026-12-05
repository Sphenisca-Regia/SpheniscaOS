# SPDX-License-Identifier: MPL-2.0
"""lock_glance: the glance cards and their privacy modes, the swipe and
return rules, and the fingerprint sensor placement."""
from __future__ import annotations

from datetime import datetime, timedelta

import lock_glance as lg

NOW = datetime(2026, 12, 5, 12, 0, 0)


class _N:
    def __init__(self, nid, app, summary, body='', minutes=0):
        self.id = nid
        self.app_name = app
        self.summary = summary
        self.body = body
        self.timestamp = NOW - timedelta(minutes=minutes)


def _five():
    return [_N(5, 'Chat', 'Lunch?', 'At noon', 1),
            _N(4, 'Mail', 'Invoice', 'Attached', 30),
            _N(3, 'Chat', 'Hi', '', 90),
            _N(2, 'Calendar', 'Standup', '', 3000),
            _N(1, 'Files', 'Synced', '', 3001)]


def test_age_text():
    assert lg.age_text(NOW, NOW) == 'now'
    assert lg.age_text(NOW - timedelta(seconds=59), NOW) == 'now'
    assert lg.age_text(NOW - timedelta(minutes=5), NOW) == '5m'
    assert lg.age_text(NOW - timedelta(hours=3), NOW) == '3h'
    assert lg.age_text(NOW - timedelta(days=3), NOW) == '3d'
    assert lg.age_text(NOW + timedelta(minutes=5), NOW) == 'now'
    assert lg.age_text(None, NOW) == ''


def test_summary_cards_newest_first_without_body():
    cards, more = lg.glance_cards(_five(), 'summary', False, NOW)
    assert [c.id for c in cards] == [5, 4, 3]
    assert cards[0].app == 'Chat' and cards[0].summary == 'Lunch?'
    assert all(c.body == '' for c in cards)
    assert [c.age for c in cards] == ['1m', '30m', '1h']
    assert more == '2 more from Calendar and Files'


def test_full_mode_keeps_the_body():
    cards, _more = lg.glance_cards(_five(), 'full', False, NOW)
    assert cards[0].body == 'At noon'


def test_private_mode_hides_the_text():
    cards, _more = lg.glance_cards(_five(), 'private', False, NOW)
    assert all(c.summary == lg.PRIVATE_TEXT and c.body == '' for c in cards)
    assert cards[1].app == 'Mail'


def test_count_off_and_dnd():
    assert lg.glance_cards(_five(), 'count', False, NOW) == (
        [], '5 notifications')
    assert lg.glance_cards(_five()[:1], 'count', False, NOW) == (
        [], '1 notification')
    assert lg.glance_cards(_five(), 'off', False, NOW) == ([], '')
    for mode in lg.PRIVACY_MODES:
        assert lg.glance_cards(_five(), mode, True, NOW) == ([], '')


def test_pairs_still_work_and_blank_rows_are_skipped():
    cards, more = lg.glance_cards(
        [('Chat', 'Hi'), ('', ''), ('Mail', '')], 'summary', False, NOW)
    assert [(c.app, c.summary, c.id, c.age) for c in cards] == [
        ('Chat', 'Hi', None, ''), ('Mail', 'Mail', None, '')]
    assert more == ''


def test_more_text():
    assert lg.more_text([]) == ''
    assert lg.more_text(['A']) == '1 more from A'
    assert lg.more_text(['A', 'A', 'B']) == '3 more from A and B'
    assert lg.more_text(['A', 'B', 'C']) == '3 more from A, B and 1 other'
    assert lg.more_text(['A', 'B', 'C', 'D', 'D']) == (
        '5 more from A, B and 2 others')
    assert lg.more_text(['', '']) == '2 more'


def test_drag_axis_waits_for_12px():
    assert lg.drag_axis(5, 5) == ''
    assert lg.drag_axis(13, 4) == 'x'
    assert lg.drag_axis(-4, -13) == 'y'


def test_card_swipe():
    assert lg.card_swipe_dismisses(140, 0, 400)
    assert lg.card_swipe_dismisses(-140, 0, 400)
    assert not lg.card_swipe_dismisses(100, 0, 400)
    assert lg.card_swipe_dismisses(40, 1500, 400)
    assert not lg.card_swipe_dismisses(40, -1500, 400)
    assert not lg.card_swipe_dismisses(5, 3000, 400)
    assert not lg.card_swipe_dismisses(300, 0, 0)


def test_glance_return_and_wake_guard():
    assert not lg.glance_return_due(100.0, 114.0)
    assert lg.glance_return_due(100.0, 115.0)
    assert lg.glance_return_due(100.0, 50.0)
    assert lg.in_wake_guard(10.0, 10.3)
    assert not lg.in_wake_guard(10.0, 10.5)
    assert not lg.in_wake_guard(10.0, 9.0)


def test_sensor_spot():
    assert lg.sensor_spot(None, ['google,caiman', 'google,zumapro']) == (
        lg.BOARD_SENSORS['google,caiman'])
    assert lg.sensor_spot(None, ['purism,librem5']) is None
    assert lg.sensor_spot('none', ['google,caiman']) is None
    assert lg.sensor_spot({'x': 0.5, 'y': 0.9, 'r': 0.05}, []) == (
        0.5, 0.9, 0.05)
    assert lg.sensor_spot({'x': 0.5, 'y': 0.9}, []) == (0.5, 0.9, 0.06)
    assert lg.sensor_spot({'x': 2, 'y': 0.9}, []) is None
    assert lg.sensor_spot({'x': 'a'}, []) is None
    assert lg.sensor_spot(42, ['google,caiman']) is None


def test_sensor_px_and_keypad_area():
    spot = (0.5, 0.8, 0.05)
    assert lg.sensor_px(spot, 400, 800) == (200.0, 640.0, 20.0)
    assert lg.sensor_px(spot, 800, 400) is None
    assert lg.sensor_px((0.5, 0.3, 0.05), 400, 800) is None
    assert lg.sensor_px(None, 400, 800) is None
    assert lg.keypad_area_height(800, None) == 800
    assert lg.keypad_area_height(800, (200.0, 640.0, 20.0)) == (
        640 - 20 - lg.SENSOR_GAP_PX)
