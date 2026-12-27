# SPDX-License-Identifier: MPL-2.0 AND MIT
#
# The wide tile (glyph, title, state line, split chevron), the edit-mode
# tile and the slider row follow a quick-settings shade released under the
# MIT licence (see xx-wm/THIRD_PARTY.md):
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
# XX-WM's own parts (the monochrome look, GTK wiring) are MPL-2.0.
"""The shade's tile widgets: wide two-column tiles, edit-mode tiles and
slider rows, drawn with Nerd Font glyphs as text in the configured font.

A ``WideTile`` is a plain holder, not a GObject subclass, so headless
tests can drive it with fake Gtk classes. ``root`` is what goes in a grid;
``button`` is the toggle the panel keeps in ``_tile_buttons``.
"""
from __future__ import annotations

import gi

gi.require_version('Gtk', '4.0')

from gi.repository import Gtk

import shade_model
from shell_log import log_exc

# Classes the panel toggles on a tile; WideTile mirrors them on the frame
# so the outline and fill follow the button.
LOOK_CLASSES = ('active', 'working', 'attention', 'unavailable')


def theme_css(preset) -> str:
    """Tiles, page dots, edit mode and the glyph slider rows.

    Monochrome: every tone is the preset foreground at some opacity. The
    tile outline is the one border the shade draws outside Settings (see
    docs/design.md, "Notification shade & quick settings")."""
    fg = preset.foreground
    bg = preset.background
    muted = preset.muted
    return f"""
box.qa-tile {{
    min-height: 64px;
    border: 1px solid alpha({fg}, 0.16);
    border-radius: 8px;
    background: none;
}}
box.qa-tile.active {{
    background: alpha({fg}, 0.14);
    border-color: alpha({fg}, 0.90);
}}
box.qa-tile.working {{
    border-style: dashed;
    border-color: alpha({fg}, 0.40);
}}
box.qa-tile.unavailable {{
    opacity: 0.45;
}}
button.qa-tile-main,
button.qa-tile-main:checked,
button.qa-tile-main:hover,
button.qa-tile-main:active,
button.qa-tile-chevron,
button.qa-tile-chevron:hover,
button.qa-tile-chevron:active {{
    background: none;
    border: none;
    box-shadow: none;
    outline: none;
    min-height: 0;
    padding: 0;
    color: {fg};
    transition: none;
}}
button.qa-tile-main {{
    padding: 10px 4px 10px 10px;
}}
button.qa-tile-main:active,
button.qa-tile-chevron:active {{
    background: alpha({fg}, 0.08);
}}
.qa-tile-glyph {{
    font-size: 20px;
    min-width: 24px;
    color: alpha({fg}, 0.62);
}}
box.qa-tile.active .qa-tile-glyph {{
    color: {fg};
}}
.qa-tile-title {{
    font-size: 13px;
    font-weight: 600;
    color: {fg};
}}
.qa-tile-state {{
    font-size: 12px;
    color: {muted};
}}
box.qa-tile.attention .qa-tile-state {{
    color: {fg};
    font-weight: 600;
}}
.qa-tile-divider {{
    min-width: 1px;
    margin: 18px 0;
    background: alpha({fg}, 0.20);
}}
button.qa-tile-chevron {{
    min-width: 34px;
    font-size: 18px;
    color: alpha({fg}, 0.70);
}}
.qa-pager-bar {{
    min-height: 44px;
    margin-top: 6px;
}}
.qa-dots {{
    font-size: 9px;
    letter-spacing: 0.3em;
    color: alpha({fg}, 0.55);
}}
button.qa-glyph-btn {{
    background: none;
    border: none;
    box-shadow: none;
    min-height: 44px;
    min-width: 44px;
    padding: 0;
    font-size: 18px;
    color: alpha({fg}, 0.70);
}}
button.qa-glyph-btn:active {{
    background: alpha({fg}, 0.08);
}}
.qa-edit-hint {{
    font-size: 12px;
    color: {muted};
    margin: 4px 0 10px 0;
}}
.qa-edit-title {{
    font-size: 14px;
    font-weight: 600;
}}
button.qa-text-btn {{
    background: none;
    border: none;
    box-shadow: none;
    min-height: 44px;
    min-width: 24px;
    padding: 0 10px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.06em;
    color: {fg};
}}
button.qa-text-btn.confirm {{
    background: {fg};
    color: {bg};
    border-radius: 4px;
}}
button.qa-edit-tile {{
    min-height: 52px;
    padding: 0 12px;
    border: 1px solid alpha({fg}, 0.16);
    border-radius: 8px;
    background: none;
    box-shadow: none;
    color: {fg};
}}
button.qa-edit-tile.lifted {{
    border-color: {fg};
    background: alpha({fg}, 0.14);
}}
button.qa-edit-tile.adding {{
    border-style: dashed;
}}
.qa-edit-badge {{
    font-size: 16px;
    color: alpha({fg}, 0.70);
}}
.qa-edit-section {{
    font-size: 11px;
    letter-spacing: 0.12em;
    color: {muted};
    margin: 14px 0 8px 0;
}}
.qa-slider-glyph {{
    font-size: 20px;
    min-width: 28px;
    color: alpha({fg}, 0.80);
}}
button.qa-slider-glyph {{
    background: none;
    border: none;
    box-shadow: none;
    padding: 0;
    min-height: 44px;
}}
.qa-slider-note {{
    font-size: 12px;
    color: {muted};
}}
.qa-panel-head {{
    min-height: 44px;
}}
.qa-panel-title {{
    font-size: 15px;
    font-weight: 600;
    color: {fg};
}}
.qa-panel-message {{
    font-size: 12px;
    font-weight: 600;
    color: {fg};
    margin: 0 4px;
}}
.qa-panel-prompt {{
    border: 1px solid alpha({fg}, 0.40);
    border-radius: 8px;
    padding: 10px 12px 4px 12px;
}}
.qa-panel-prompt-title {{
    font-size: 14px;
    font-weight: 600;
    color: {fg};
}}
.qa-panel-prompt-body {{
    font-size: 12px;
    color: {muted};
}}
entry.qa-panel-entry,
passwordentry.qa-panel-entry {{
    min-height: 40px;
    background: none;
    border: none;
    border-bottom: 1px solid alpha({fg}, 0.55);
    border-radius: 0;
    box-shadow: none;
    color: {fg};
}}
.qa-panel-section {{
    font-size: 11px;
    letter-spacing: 0.12em;
    color: {muted};
    margin: 12px 4px 4px 4px;
}}
.qa-panel-note {{
    font-size: 12px;
    color: {muted};
    margin: 6px 4px;
}}
button.qa-panel-row {{
    background: none;
    border: none;
    box-shadow: none;
    border-radius: 8px;
    min-height: 52px;
    padding: 0 8px;
    color: {fg};
}}
button.qa-panel-row:active {{
    background: alpha({fg}, 0.08);
}}
button.qa-panel-row.active {{
    background: alpha({fg}, 0.10);
}}
.qa-panel-glyph {{
    font-size: 20px;
    min-width: 28px;
    color: alpha({fg}, 0.75);
}}
.qa-panel-name {{
    font-size: 14px;
    color: {fg};
}}
.qa-panel-status {{
    font-size: 12px;
    color: {muted};
}}
.qa-panel-trailing {{
    font-size: 14px;
    color: alpha({fg}, 0.60);
}}
"""


def _label(text: str, css: str, xalign: float = 0.0) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=xalign)
    lbl.add_css_class(css)
    return lbl


def _ellipsize(lbl: Gtk.Label) -> Gtk.Label:
    try:
        from gi.repository import Pango
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        lbl.set_single_line_mode(True)
    except Exception:
        log_exc('shade_tiles._ellipsize')
    return lbl


class WideTile:
    """One quick tile: a toggle (glyph, title, state line) and, when the
    tile has details, a chevron behind a hairline divider."""

    def __init__(self, key: str, on_toggle=None, on_detail=None,
                 chevron: bool = False) -> None:
        self.key = key
        self.unavailable_reason: str | None = None
        info = shade_model.info(key)
        self.root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.root.add_css_class('qa-tile')
        self.root.set_hexpand(True)
        self.button = Gtk.ToggleButton()
        self.button.add_css_class('qa-tile-main')
        self.button.set_hexpand(True)
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.glyph = _label(info.glyph_off if info else '', 'qa-tile-glyph', 0.5)
        self.glyph.set_valign(Gtk.Align.CENTER)
        body.append(self.glyph)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_valign(Gtk.Align.CENTER)
        text.set_hexpand(True)
        self.title = _ellipsize(_label(shade_model.short_title(key),
                                       'qa-tile-title'))
        self.state = _ellipsize(_label('…', 'qa-tile-state'))
        text.append(self.title)
        text.append(self.state)
        body.append(text)
        self.button.set_child(body)
        self.button.set_tooltip_text(shade_model.title(key))
        self.root.append(self.button)
        self.chevron = None
        if chevron:
            divider = Gtk.Box()
            divider.add_css_class('qa-tile-divider')
            self.root.append(divider)
            self.chevron = Gtk.Button(label=shade_model.GLYPH_CHEVRON)
            self.chevron.add_css_class('qa-tile-chevron')
            self.chevron.set_tooltip_text(
                f'{shade_model.title(key)} details')
            if on_detail is not None:
                self.chevron.connect('clicked', lambda _b: on_detail(key))
            self.root.append(self.chevron)
        if on_toggle is not None:
            self.button.connect('toggled', lambda b: on_toggle(b))

    def set_class(self, css: str, on: bool) -> None:
        for widget in (self.root, self.button):
            try:
                if on:
                    widget.add_css_class(css)
                else:
                    widget.remove_css_class(css)
            except Exception:
                log_exc('shade_tiles.WideTile.set_class')

    def set_glyph(self, text: str) -> None:
        if text:
            self.glyph.set_text(text)

    def set_unavailable(self, reason: str | None) -> None:
        """Grey the tile with ``reason`` as its state line; taps do
        nothing. None makes it a live tile again."""
        self.unavailable_reason = reason
        self.set_class('unavailable', reason is not None)
        self.button.set_sensitive(reason is None)
        if reason is not None:
            self.state.set_text(reason)
            info = shade_model.info(self.key)
            if info is not None:
                self.glyph.set_text(info.glyph_off)


def edit_tile(key: str, adding: bool, on_click=None) -> Gtk.Button:
    """A tile in edit mode: glyph, title and a "−" (on the sheet, tap to
    remove) or "+" (in "Add tiles", tap to add) badge."""
    info = shade_model.info(key)
    btn = Gtk.Button()
    btn.add_css_class('qa-edit-tile')
    if adding:
        btn.add_css_class('adding')
    btn.set_hexpand(True)
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    glyph = _label(info.glyph_on if info else '', 'qa-tile-glyph', 0.5)
    row.append(glyph)
    name = _ellipsize(_label(shade_model.title(key), 'qa-tile-title'))
    name.set_hexpand(True)
    row.append(name)
    row.append(_label('+' if adding else '−', 'qa-edit-badge', 1.0))
    btn.set_child(row)
    btn.set_tooltip_text(
        f'Add {shade_model.title(key)}' if adding
        else f'Remove {shade_model.title(key)}')
    btn.xx_tile_key = key
    if on_click is not None:
        btn.connect('clicked', lambda _b: on_click(key))
    return btn


def glyph_button(glyph: str, tooltip: str, on_click=None) -> Gtk.Button:
    btn = Gtk.Button(label=glyph)
    btn.add_css_class('qa-glyph-btn')
    btn.set_tooltip_text(tooltip)
    if on_click is not None:
        btn.connect('clicked', lambda _b: on_click())
    return btn


def text_button(text: str, tooltip: str = '', on_click=None) -> Gtk.Button:
    btn = Gtk.Button(label=text)
    btn.add_css_class('qa-text-btn')
    if tooltip:
        btn.set_tooltip_text(tooltip)
    if on_click is not None:
        btn.connect('clicked', lambda _b: on_click())
    return btn


def place(grid, widgets, columns: int) -> None:
    """Attach ``widgets`` to ``grid`` row by row, ``columns`` wide."""
    columns = max(1, int(columns))
    for idx, widget in enumerate(widgets):
        grid.attach(widget, idx % columns, idx // columns, 1, 1)


def detach(widget) -> None:
    """Take ``widget`` out of whatever container holds it."""
    try:
        parent = widget.get_parent()
    except Exception:
        return
    if parent is None:
        return
    try:
        parent.remove(widget)
    except Exception:
        try:
            widget.unparent()
        except Exception:
            log_exc('shade_tiles.detach: unparent')


def clear(container) -> None:
    """Remove every child of a Box or Grid."""
    try:
        child = container.get_first_child()
    except Exception:
        return
    while child is not None:
        nxt = child.get_next_sibling()
        try:
            container.remove(child)
        except Exception:
            break
        child = nxt
