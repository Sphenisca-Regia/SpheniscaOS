# SPDX-License-Identifier: MPL-2.0
"""The shade's pure tile model: layout rules, pages, edit operations,
state lines, glyphs and touch thresholds (shade_model.py)."""
import json

import pytest

import shade_model as m


def test_catalog_keys_unique_and_default_layout_known():
    keys = [t.key for t in m.CATALOG]
    assert len(keys) == len(set(keys))
    assert all(m.known(k) for k in m.DEFAULT_LAYOUT)
    assert set(m.DEFAULT_LAYOUT) == set(keys)


def test_default_layout_keeps_the_old_order():
    # The silent migration relies on this: an upgraded sheet looks the same.
    assert m.DEFAULT_LAYOUT[:4] == ('wifi', 'bt', 'data', 'airplane')
    assert m.quick_row(m.defaults()) == ['wifi', 'bt', 'data', 'airplane']


def test_sanitize_drops_unknown_duplicates_and_non_strings():
    assert m.sanitize(['torch', 'bogus', 3, None, 'wifi', 'torch']) == ['torch', 'wifi']


def test_sanitize_non_list_is_default_empty_stays_empty():
    assert m.sanitize(None) == list(m.DEFAULT_LAYOUT)
    assert m.sanitize('wifi') == list(m.DEFAULT_LAYOUT)
    assert m.sanitize({'tiles': []}) == list(m.DEFAULT_LAYOUT)
    assert m.sanitize([]) == []


def test_defaults_is_a_fresh_copy():
    a = m.defaults()
    a.append('x')
    assert m.defaults() == list(m.DEFAULT_LAYOUT)


@pytest.mark.parametrize('text,expected', [
    ('wifi bt', ['wifi', 'bt']),
    ('wifi,bt, torch', ['wifi', 'bt', 'torch']),
    ('["dnd", "nope", "dnd"]', ['dnd', 'nope']),
    ('wifi, auto_br', ['wifi', 'auto_br']),
    ('wifi; rm -rf', None),
    ('WIFI', None),
    ('', None),
    (None, None),
    ('[not json', None),
    ('{"tiles": []}', None),
])
def test_parse_list(text, expected):
    assert m.parse_list(text) == expected


def test_move_forward_backward_and_clamped():
    base = ['wifi', 'bt', 'data', 'torch']
    assert m.move(base, 0, 2) == ['bt', 'data', 'wifi', 'torch']
    assert m.move(base, 3, 0) == ['torch', 'wifi', 'bt', 'data']
    assert m.move(base, 1, 99) == ['wifi', 'data', 'torch', 'bt']
    assert m.move(base, 1, -5) == ['bt', 'wifi', 'data', 'torch']
    assert m.move(base, 9, 0) == base
    assert m.move(base, -1, 0) == base


def test_add_appends_or_inserts_and_refuses_dupes_and_unknown():
    assert m.add(['wifi'], 'bt') == ['wifi', 'bt']
    assert m.add(['wifi', 'bt'], 'torch', 1) == ['wifi', 'torch', 'bt']
    assert m.add(['wifi'], 'wifi') == ['wifi']
    assert m.add(['wifi'], 'nfc') == ['wifi']
    assert m.add(['wifi'], 'bt', 7) == ['wifi', 'bt']


def test_remove_and_available():
    layout = m.remove(m.defaults(), 'torch')
    assert 'torch' not in layout
    assert m.available(layout) == ['torch']
    assert m.available(m.defaults()) == []
    # Hidden (software missing) tiles are not offered either.
    assert m.available(['wifi'], hidden={'record'})[:3] == ['bt', 'data', 'airplane']
    assert 'record' not in m.available(['wifi'], hidden={'record'})


def test_is_default():
    assert m.is_default(m.defaults())
    assert m.is_default(None)
    assert not m.is_default(m.move(m.defaults(), 0, 1))
    assert not m.is_default([])


def test_pages_always_at_least_one():
    assert m.pages([]) == [[]]
    assert m.pages(m.defaults(), 8) == [
        list(m.DEFAULT_LAYOUT[0:8]), list(m.DEFAULT_LAYOUT[8:16]),
        list(m.DEFAULT_LAYOUT[16:])]
    assert m.pages(['wifi', 'bt', 'torch'], 2) == [['wifi', 'bt'], ['torch']]
    assert m.pages(['wifi'], 0) == [['wifi']]


@pytest.mark.parametrize('value,expected', [
    (8, 8), (6, 6), (1, m.MIN_PAGE_SIZE), (99, m.MAX_PAGE_SIZE),
    ('8', 8), (None, 8), (True, 8), (4.0, 8),
])
def test_page_size(value, expected):
    assert m.page_size(value) == expected


def test_visible_drops_hidden():
    assert m.visible(['wifi', 'record', 'bt'], {'record'}) == ['wifi', 'bt']


def test_page_dots():
    assert m.page_dots(1, 0) == ''
    assert m.page_dots(3, 1) == '○ ● ○'
    assert m.page_dots(2, 9) == '○ ●'


@pytest.mark.parametrize('width,cols', [
    (0, 2), (320, 2), (360, 2), (540, 3), (720, 4), (2000, 4), (None, 2)])
def test_columns_for_width(width, cols):
    assert m.columns_for_width(width) == cols


def test_index_at():
    # 2 columns of 100x60 cells, 5 tiles.
    assert m.index_at(10, 10, 2, 100, 60, 5) == 0
    assert m.index_at(150, 10, 2, 100, 60, 5) == 1
    assert m.index_at(150, 70, 2, 100, 60, 5) == 3
    assert m.index_at(150, 130, 2, 100, 60, 5) == 4   # clamped to the last
    assert m.index_at(-50, -50, 2, 100, 60, 5) == 0
    assert m.index_at(999, 10, 2, 100, 60, 5) == 1
    assert m.index_at(0, 0, 2, 100, 60, 0) == -1


def test_data_glyph():
    crossed = chr(0xF0783)
    assert m.data_glyph(False, True, 80) == crossed
    assert m.data_glyph(True, False, 80) == crossed
    assert m.data_glyph(True, True, -1) == crossed
    assert m.data_glyph(True, True, None) == crossed
    assert m.data_glyph(True, True, 0) == m.DATA_BARS[0]
    assert m.data_glyph(True, True, 25) == m.DATA_BARS[0]
    assert m.data_glyph(True, True, 26) == m.DATA_BARS[1]
    assert m.data_glyph(True, True, 100) == m.DATA_BARS[3]
    assert m.data_glyph(True, True, 500) == m.DATA_BARS[3]


def test_wifi_bars():
    assert m.wifi_bars(0) == m.WIFI_BARS[0]
    assert m.wifi_bars(20) == m.WIFI_BARS[0]
    assert m.wifi_bars(21) == m.WIFI_BARS[1]
    assert m.wifi_bars(100) == m.WIFI_BARS[4]
    assert m.wifi_bars('junk') == m.WIFI_BARS[0]


def test_glyphs_are_single_private_use_codepoints():
    for t in m.CATALOG:
        for g in (t.glyph_on, t.glyph_off):
            assert len(g) == 1 and 0xF0000 <= ord(g) <= 0xFFFFD, t.key
    assert m.tile_glyph('bt', True, 'Buds') == m.GLYPH_BT_CONNECTED
    assert m.tile_glyph('bt', False) == m.info('bt').glyph_off
    assert m.tile_glyph('nope', True) == m.info('nope').glyph_on
    assert m.tile_glyph('bogus', True) == ''


@pytest.mark.parametrize('args,kw,expected', [
    (('data', None), {'unavailable': True}, 'No modem'),
    (('torch', True), {'unavailable': True}, 'No flash LED'),
    (('wifi', True, 'HomeNet'), {}, 'HomeNet'),
    (('wifi', True), {}, 'Not connected'),
    (('wifi', False), {}, 'Off'),
    (('bt', True, 'Buds'), {}, 'Buds'),
    (('caffeine', True), {}, 'Screen stays on'),
    (('torch', True), {}, 'On'),
    (('torch', None), {}, '…'),
    (('tailscale', False, 'Sign in'), {}, 'Sign in'),
    (('wifi', False), {'working': True, 'turning_on': True}, 'Turning on…'),
    (('wifi', True), {'working': True, 'turning_on': False}, 'Turning off…'),
    (('bogus', True), {'unavailable': True}, 'Unavailable'),
])
def test_state_line(args, kw, expected):
    assert m.state_line(*args, **kw) == expected


def test_unavailable_strings_cover_hardware_tiles():
    for key in ('wifi', 'bt', 'data', 'torch', 'auto_br', 'location', 'hotspot'):
        assert m.UNAVAILABLE[key]
    assert m.HIDE_WHEN_MISSING <= set(m.UNAVAILABLE)


# ---- touch thresholds --------------------------------------------------

def test_swipe_outcome_distance():
    w = 300
    assert m.swipe_outcome(0, 0, w) == 0
    assert m.swipe_outcome(w * 0.34, 0, w) == 0
    assert m.swipe_outcome(w * 0.35, 0, w) == 1
    assert m.swipe_outcome(-w * 0.5, 0, w) == -1


def test_swipe_outcome_fling_needs_a_tenth_and_same_direction():
    w = 300
    assert m.swipe_outcome(w * 0.11, 950, w) == 1
    assert m.swipe_outcome(-w * 0.11, -950, w) == -1
    assert m.swipe_outcome(w * 0.09, 2000, w) == 0      # not far enough
    assert m.swipe_outcome(w * 0.2, -2000, w) == 0      # flicked back
    assert m.swipe_outcome(w * 0.2, 899, w) == 0        # too slow


def test_swipe_outcome_bad_input():
    assert m.swipe_outcome(50, 0, 0) == 0
    assert m.swipe_outcome(float('nan'), 0, 300) == 0
    assert m.swipe_outcome('x', 0, 300) == 0
    assert m.swipe_outcome(200, None, 300) == 1


def test_row_opacity():
    assert m.row_opacity(0, 300) == 1.0
    assert m.row_opacity(150, 300) == pytest.approx(0.7)
    assert m.row_opacity(-900, 300) == pytest.approx(0.4)
    assert m.row_opacity(10, 0) == 1.0


@pytest.mark.parametrize('dy,vy,expected', [
    (-60, 0, 'close'), (-59, 0, 'stay'), (-10, -900, 'close'),
    (-10, -899, 'stay'), (40, 0, 'expand'), (39, 0, 'stay'), (0, 0, 'stay')])
def test_sheet_release(dy, vy, expected):
    assert m.sheet_release(dy, vy) == expected


@pytest.mark.parametrize('dx,vx,page,count,expected', [
    (-20, -400, 0, 3, 1),     # fling left: next page
    (20, 400, 1, 3, 0),       # fling right: previous
    (-5, -400, 0, 3, 0),      # too short to be a fling
    (-200, 0, 0, 3, 1),       # dragged past half the width
    (-100, 0, 0, 3, 0),
    (-200, 0, 2, 3, 2),       # no page after the last
    (200, 0, 0, 3, 0),
])
def test_page_release(dx, vx, page, count, expected):
    assert m.page_release(dx, vx, 360, page, count) == expected


def test_thresholds_are_sane():
    assert m.ROW_DRAG_PX < m.PULL_EXPAND_PX < m.CLOSE_DRAG_PX
    assert m.EDIT_HOLD_MS < m.LONG_PRESS_MS
    assert m.ROW_FLING_FRACTION < m.ROW_DISMISS_FRACTION


def test_text_helpers():
    assert m.slider_text(49.6) == '50%'
    assert m.slider_text(150) == '100%'
    assert m.slider_text(None) == ''


def test_layout_round_trips_through_json():
    layout = m.move(m.remove(m.defaults(), 'night'), 5, 0)
    assert m.sanitize(json.loads(json.dumps(layout))) == layout


def test_drag_velocity():
    v = m.DragVelocity()
    assert v.velocity() == 0.0
    v.add(0, 1.0)
    assert v.velocity() == 0.0
    v.add(30, 1.02)
    v.add(60, 1.04)
    assert round(v.velocity()) == 1500
    # Old points fall out of the 100 ms window: a pause then a slow move.
    v.add(60, 1.50)
    v.add(62, 1.52)
    assert abs(v.velocity()) < 200
    v.reset()
    assert v.velocity() == 0.0
