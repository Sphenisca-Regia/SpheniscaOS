# SPDX-License-Identifier: MPL-2.0
"""The quick-settings panel's wide tiles, pages, edit mode and greyed
(unavailable) tiles, driven headlessly: shade_tiles and quick_actions get
stand-in Gtk widgets, so nothing real is built (real Gtk needs a display).
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'launcher' / 'src'))
sys.path.insert(0, str(Path(__file__).parent.parent.parent / 'common'))

import quick_actions  # noqa: E402
import shade_model  # noqa: E402
import shade_tiles  # noqa: E402


class _W:
    """A forgiving stand-in widget: records children, classes, text,
    handlers and visibility; any other setter is a no-op."""

    def __init__(self, *args, label=None, **kwargs):
        self.kwargs = kwargs
        self.children: list = []
        self.classes: set[str] = set()
        self.text = label if label is not None else kwargs.get('label', '')
        self.label = self.text
        self.handlers: dict = {}
        self.visible = True
        self.sensitive = True
        self.tooltip = None
        self.parent = None
        self.child = None
        self.active = False
        self.controllers: list = []
        self.cells: list = []

    # containers
    def append(self, w):
        self.children.append(w)
        if hasattr(w, 'parent'):
            w.parent = self

    def attach(self, w, col, row, w_, h_):
        self.cells.append((w, col, row))
        self.append(w)

    def add_named(self, w, name):
        self.append(w)

    def remove(self, w):
        self.children.remove(w)
        self.cells = [c for c in self.cells if c[0] is not w]
        w.parent = None

    def get_parent(self):
        return self.parent

    def get_first_child(self):
        return self.children[0] if self.children else None

    def get_next_sibling(self):
        sibs = self.parent.children if self.parent else []
        i = sibs.index(self)
        return sibs[i + 1] if i + 1 < len(sibs) else None

    def set_child(self, w):
        self.child = w

    # state
    def add_css_class(self, c):
        self.classes.add(c)

    def remove_css_class(self, c):
        self.classes.discard(c)

    def set_text(self, t):
        self.text = t

    def set_label(self, t):
        self.label = t

    def set_visible(self, v):
        self.visible = bool(v)

    def set_sensitive(self, v):
        self.sensitive = bool(v)

    def set_tooltip_text(self, t):
        self.tooltip = t

    def set_active(self, v):
        self.active = bool(v)

    def get_active(self):
        return self.active

    def connect(self, signal, cb, *args):
        self.handlers[signal] = cb
        return 1

    def add_controller(self, c):
        self.controllers.append(c)

    def set_visible_child(self, w):
        self.visible_child = w

    def __getattr__(self, name):
        if name.startswith('set_') or name.startswith('get_'):
            return lambda *a, **k: None
        raise AttributeError(name)


class _Gesture(_W):
    @classmethod
    def new(cls):
        return cls()


class _Scale(_W):
    @classmethod
    def new_with_range(cls, *args):
        return cls()


_FAKE_GTK = SimpleNamespace(
    Box=_W, Grid=_W, Label=_W, Button=_W, ToggleButton=_W, Stack=_W,
    CenterBox=_W, Separator=_W, Scale=_Scale,
    GestureLongPress=_Gesture, GestureDrag=_Gesture,
    Orientation=SimpleNamespace(HORIZONTAL=0, VERTICAL=1),
    Align=SimpleNamespace(START=0, END=1, CENTER=2, FILL=3),
    StackTransitionType=SimpleNamespace(SLIDE_LEFT_RIGHT=0),
    EventSequenceState=SimpleNamespace(CLAIMED=2),
)


@pytest.fixture
def fake_gtk(monkeypatch):
    monkeypatch.setattr(shade_tiles, 'Gtk', _FAKE_GTK)
    monkeypatch.setattr(quick_actions, 'Gtk', _FAKE_GTK)
    monkeypatch.setattr(quick_actions, 'GLib', SimpleNamespace(
        timeout_add=lambda ms, cb: 7, source_remove=lambda t: None))
    return _FAKE_GTK


class _Config:
    def __init__(self, layout=None, page_size=8):
        self.quick_tiles = list(layout) if layout is not None \
            else shade_model.defaults()
        self.quick_tiles_page_size = page_size
        self.saved: list[list[str]] = []

    def set_quick_tiles(self, layout):
        self.quick_tiles = shade_model.sanitize(layout)
        self.saved.append(list(self.quick_tiles))


def _plain_panel_type():
    """QuickActionsPanel's methods on a plain class: the real class may be
    a GObject type (when another test imported quick_actions over real
    Gtk), which object.__new__ refuses."""
    import types as _types
    ns = {}
    for klass in reversed(quick_actions.QuickActionsPanel.__mro__):
        if klass.__module__ != 'quick_actions':
            continue
        for name, value in vars(klass).items():
            if name in ('__init__', '__new__'):
                continue
            if isinstance(value, (_types.FunctionType, property,
                                  staticmethod, classmethod)):
                ns[name] = value
    return type('PlainPanel', (), ns)


_PanelType = _plain_panel_type()


def _tile(key):
    return quick_actions._TileDef(key, key, lambda: False, lambda v: None, 1)


def _panel(usable=('wifi', 'bt', 'data', 'airplane', 'saver', 'caffeine'),
           cache=None, layout=None, page_size=8):
    """A built panel over stand-in widgets with the given tiles usable."""
    panel = _PanelType()
    panel._config = _Config(layout, page_size)
    panel._tile_buttons = {}
    panel._tile_state = {}
    panel._tile_details = {}
    panel._state_labels = {}
    panel._readouts = {}
    panel._updating = False
    panel._hw_gate_cache = (dict(cache) if cache is not None
                            else {'hotspot': False, 'location': False})
    panel._worker_threads = []
    panel._slider_pending = {}
    panel._slider_timers = {}
    panel._slider_touched = {}
    panel._syncing_sliders = False
    panel._on_open_settings = None
    panel._tile_views = {}
    panel._unavailable = {}
    panel._dnd = panel._focus = panel._nope = None
    panel._tiles = lambda include_slow_gates=True: [_tile(k) for k in usable]
    panel._sync_sliders_to_live_state_async = lambda: None
    panel.append = lambda w: None
    panel._build()
    return panel


def _grid_keys(grid):
    cells = sorted(grid.cells, key=lambda c: (c[2], c[1]))
    return [w._view_key for w, _col, _row in cells
            if getattr(w, '_view_key', None)]


@pytest.fixture(autouse=True)
def _tag_roots(monkeypatch):
    """Tag each WideTile root with its key so the grids can be read."""
    real_init = shade_tiles.WideTile.__init__

    def init(self, key, *a, **k):
        real_init(self, key, *a, **k)
        self.root._view_key = key
    monkeypatch.setattr(shade_tiles.WideTile, '__init__', init)


# --- WideTile --------------------------------------------------------------

class TestWideTile:
    def test_parts_and_chevron(self, fake_gtk):
        seen = []
        tile = shade_tiles.WideTile('wifi', on_toggle=seen.append,
                                    on_detail=seen.append, chevron=True)
        assert 'qa-tile' in tile.root.classes
        assert tile.title.text == 'Wi-Fi'
        assert tile.glyph.text == shade_model.info('wifi').glyph_off
        assert tile.chevron.label == shade_model.GLYPH_CHEVRON
        assert tile.chevron.tooltip == 'Wi-Fi details'
        tile.chevron.handlers['clicked'](tile.chevron)
        assert seen == ['wifi']

    def test_no_chevron_without_details(self, fake_gtk):
        tile = shade_tiles.WideTile('caffeine', chevron=False)
        assert tile.chevron is None
        assert len(tile.root.children) == 1

    def test_short_title_with_full_tooltip(self, fake_gtk):
        tile = shade_tiles.WideTile('airplane')
        assert tile.title.text == 'Airplane'
        assert tile.button.tooltip == 'Airplane mode'

    def test_unavailable_greys_and_says_why(self, fake_gtk):
        tile = shade_tiles.WideTile('data')
        tile.set_unavailable('No modem')
        assert 'unavailable' in tile.root.classes
        assert tile.button.sensitive is False
        assert tile.state.text == 'No modem'
        tile.set_unavailable(None)
        assert 'unavailable' not in tile.root.classes
        assert tile.button.sensitive is True

    def test_classes_mirror_on_root_and_button(self, fake_gtk):
        tile = shade_tiles.WideTile('bt')
        tile.set_class('active', True)
        assert 'active' in tile.root.classes and 'active' in tile.button.classes
        tile.set_class('active', False)
        assert not ({'active'} & (tile.root.classes | tile.button.classes))

    def test_edit_tile_badges(self, fake_gtk):
        hits = []
        rm = shade_tiles.edit_tile('torch', False, hits.append)
        add = shade_tiles.edit_tile('torch', True, hits.append)
        assert rm.tooltip == 'Remove Torch' and add.tooltip == 'Add Torch'
        assert 'adding' in add.classes and 'adding' not in rm.classes
        rm.handlers['clicked'](rm)
        assert hits == ['torch']


def test_short_titles_fit_a_narrow_tile():
    # Half a 360 px screen leaves room for about nine characters.
    for info in shade_model.CATALOG:
        assert len(shade_model.short_title(info.key)) <= 9, info.key


# --- layout: collapsed row, pages ------------------------------------------

class TestLayout:
    def test_collapsed_row_is_first_four_configured(self, fake_gtk):
        panel = _panel()
        assert _grid_keys(panel.tier1_grid) == ['wifi', 'bt', 'data', 'airplane']
        assert panel.tier1_grid.visible is True

    def test_configured_order_is_followed(self, fake_gtk):
        panel = _panel(layout=['saver', 'wifi', 'caffeine', 'bt', 'data'])
        assert _grid_keys(panel.tier1_grid) == ['saver', 'wifi', 'caffeine', 'bt']

    def test_two_wide_columns(self, fake_gtk):
        panel = _panel()
        cols = sorted({c for _w, c, _r in panel.tier1_grid.cells})
        assert cols == [0, 1]

    def test_expanded_pages_with_dots(self, fake_gtk):
        panel = _panel(page_size=4)
        panel.expand(True)
        assert panel.tier1_grid.visible is False
        assert len(panel._page_grids) >= 2
        assert _grid_keys(panel._page_grids[0]) == [
            'wifi', 'bt', 'data', 'airplane']
        assert panel._dots.text == shade_model.page_dots(
            len(panel._page_grids), 0)

    def test_collapse_returns_tiles_to_the_row(self, fake_gtk):
        panel = _panel()
        panel.expand(True)
        panel.expand(False)
        assert panel.tier1_grid.visible is True
        assert _grid_keys(panel.tier1_grid) == ['wifi', 'bt', 'data', 'airplane']
        # One widget per tile: it moved, it was not rebuilt.
        assert len(panel._tile_views) == len(set(panel._tile_views))

    def test_page_swipe_turns_and_clamps(self, fake_gtk, monkeypatch):
        panel = _panel(page_size=2)
        panel.expand(True)
        count = len(panel._page_grids)
        panel._show_page(1)
        assert panel._page == 1
        panel._show_page(99)
        assert panel._page == count - 1
        panel._show_page(-3)
        assert panel._page == 0

    def test_missing_hardware_tile_is_greyed_not_hidden(self, fake_gtk):
        # torch has no _TileDef (no flash LED): it stays where the layout
        # puts it, greyed, saying why.
        panel = _panel(layout=['torch', 'wifi'])
        view = panel._tile_views['torch']
        assert _grid_keys(panel.tier1_grid) == ['torch', 'wifi']
        assert view.unavailable_reason == 'No flash LED'
        assert 'torch' not in panel._tile_buttons

    def test_missing_software_tile_leaves_the_sheet(self, fake_gtk):
        panel = _panel(layout=['record', 'wifi'])
        assert _grid_keys(panel.tier1_grid) == ['wifi']
        assert 'record' in panel._hidden_tiles

    def test_state_tiles_without_backing_leave_the_sheet(self, fake_gtk):
        panel = _panel(layout=['dnd', 'focus', 'nope', 'wifi'])
        assert _grid_keys(panel.tier1_grid) == ['wifi']

    def test_slow_probe_pending_hides_until_it_lands(self, fake_gtk):
        panel = _panel(layout=['hotspot', 'wifi'], cache={})
        assert _grid_keys(panel.tier1_grid) == ['wifi']
        panel._hw_gate_cache['hotspot'] = False
        panel._render_tiles()
        assert _grid_keys(panel.tier1_grid) == ['hotspot', 'wifi']
        assert panel._tile_views['hotspot'].unavailable_reason == 'No Wi-Fi radio'


# --- tile painting -----------------------------------------------------------

class TestPainting:
    def test_state_paints_view_glyph_and_line(self, fake_gtk):
        panel = _panel()
        panel._apply_tile_state('wifi', True, 'HomeNet')
        view = panel._tile_views['wifi']
        assert 'active' in view.root.classes
        assert view.state.text == 'HomeNet'
        assert view.glyph.text == shade_model.tile_glyph('wifi', True, 'HomeNet')
        panel._apply_tile_state('wifi', False)
        assert 'active' not in view.root.classes
        assert view.state.text == 'Off'

    def test_no_modem_greys_data_and_keeps_saying_so(self, fake_gtk):
        panel = _panel()
        panel._apply_queried_states(
            {'data': True}, {}, None, quick_actions.radio_presence({2}, True))
        view = panel._tile_views['data']
        assert view.unavailable_reason == 'No modem'
        assert view.state.text == 'No modem'
        assert 'active' not in view.root.classes
        assert view.button.sensitive is False

    def test_modem_appearing_brings_data_back(self, fake_gtk):
        panel = _panel()
        panel._apply_queried_states({'data': False}, {}, None,
                                    {'data': 'No modem'})
        panel._apply_queried_states({'data': True}, {}, None, {})
        view = panel._tile_views['data']
        assert view.unavailable_reason is None
        assert view.state.text == 'On'
        assert view.button.sensitive is True

    def test_location_gate_greys_in_place(self, fake_gtk):
        panel = _panel(usable=('wifi', 'location'), layout=['location', 'wifi'],
                       cache={'location': True, 'hotspot': False})
        panel._location = SimpleNamespace(is_active=lambda: True)
        panel._apply_location_gate(False)
        view = panel._tile_views['location']
        assert view.unavailable_reason == 'Unavailable'
        assert panel._tile_buttons['location'].visible is True
        panel._apply_location_gate(True)
        assert view.unavailable_reason is None


# --- edit mode -------------------------------------------------------------

class TestEditMode:
    def test_pencil_enters_and_done_leaves(self, fake_gtk):
        panel = _panel()
        panel.expand(True)
        panel._edit_btn.handlers['clicked'](panel._edit_btn)
        assert panel._editing is True
        assert panel._edit_box.visible is True
        assert panel.tier1_grid.visible is False
        panel.set_editing(False)
        assert panel._edit_box.visible is False

    def test_tap_removes_and_persists(self, fake_gtk):
        panel = _panel()
        panel.set_editing(True)
        panel._edit_tap('bt')
        assert 'bt' not in panel._config.quick_tiles
        assert panel._config.saved[-1] == panel._config.quick_tiles

    def test_add_appends_and_persists(self, fake_gtk):
        panel = _panel(layout=['wifi'])
        panel.set_editing(True)
        panel._edit_add('saver')
        assert panel._config.quick_tiles == ['wifi', 'saver']

    def test_lift_then_tap_moves(self, fake_gtk):
        panel = _panel(layout=['wifi', 'bt', 'data', 'airplane'])
        panel.set_editing(True)
        panel._edit_lift('airplane')
        panel._edit_tap('wifi')
        assert panel._config.quick_tiles[:4] == ['airplane', 'wifi', 'bt', 'data']
        assert panel._lifted is None

    def test_drag_drop_uses_grid_slot(self, fake_gtk):
        panel = _panel(layout=['wifi', 'bt', 'data', 'airplane'])
        panel.set_editing(True)
        panel._edit_cell = (100, 50)
        panel._edit_lift('wifi')
        panel._edit_drop(150, 75)    # column 1, row 1 -> slot 3
        assert panel._config.quick_tiles[:4] == ['bt', 'data', 'airplane', 'wifi']

    def test_moves_skip_hidden_tiles_in_the_layout(self, fake_gtk):
        # 'record' is configured but not installed: moving visible tiles
        # keeps it in the saved layout.
        panel = _panel(layout=['wifi', 'record', 'bt', 'data'])
        panel.set_editing(True)
        panel._edit_lift('data')
        panel._edit_tap('wifi')
        assert panel._config.quick_tiles == ['data', 'wifi', 'record', 'bt']

    def test_reset_needs_two_taps(self, fake_gtk):
        panel = _panel(layout=['wifi'])
        panel.set_editing(True)
        panel._on_reset()
        assert panel._reset_btn.label == 'Reset?'
        assert 'confirm' in panel._reset_btn.classes
        assert panel._config.quick_tiles == ['wifi']
        panel._on_reset()
        assert panel._config.quick_tiles == shade_model.defaults()

    def test_reset_disarms(self, fake_gtk):
        panel = _panel(layout=['wifi'])
        panel.set_editing(True)
        panel._on_reset()
        panel._disarm_reset()
        assert panel._reset_btn.label == 'Reset'
        assert 'confirm' not in panel._reset_btn.classes

    def test_collapse_leaves_edit_mode(self, fake_gtk):
        panel = _panel()
        panel.expand(True)
        panel.set_editing(True)
        panel.expand(False)
        assert panel._editing is False


# --- pure helpers ------------------------------------------------------------

class TestRadioPresence:
    def test_phone_with_everything(self):
        types = {quick_actions._NM_DEV_WIFI, quick_actions._NM_DEV_MODEM}
        assert quick_actions.radio_presence(types, True) == {}

    def test_no_modem(self):
        out = quick_actions.radio_presence({quick_actions._NM_DEV_WIFI}, False)
        assert out == {'data': 'No modem'}

    def test_nothing_at_all(self):
        out = quick_actions.radio_presence(set(), None)
        assert out == {'data': 'No modem', 'wifi': 'No Wi-Fi radio',
                       'bt': 'No adapter', 'airplane': 'No radios'}

    def test_networkmanager_unknown_greys_nothing_it_owns(self):
        assert quick_actions.radio_presence(None, True) == {}


class TestSinkMute:
    @pytest.mark.parametrize('text,want', [
        ('Mute: yes\n', True), ('Mute: no', False),
        ('', None), ('garbage', None), ('Mute: maybe', None)])
    def test_parse(self, text, want):
        assert quick_actions.parse_sink_mute(text) is want
