# SPDX-License-Identifier: MPL-2.0
"""Shell buttons are at least 44 px high.

Reads the style text in the source, so a new small button fails here
before anyone has to miss it with a thumb.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / 'launcher' / 'src'
MIN_PX = 44

_RULE = re.compile(r'^([^\n{}]+?) \{\{\n(.*?)^\}\}', re.M | re.S)
_SIZE = re.compile(r'min-(height|width): *(\d+)px')


def rules(text: str):
    """(selector, {'height': px, 'width': px}) of each f-string rule."""
    for match in _RULE.finditer(text):
        yield match[1], {k: int(v) for k, v in _SIZE.findall(match[2])}


def small_buttons(text: str) -> list[str]:
    return [f'{sel}: {size["height"]}px' for sel, size in rules(text)
            if sel.startswith('button.')
            and size.get('height', MIN_PX) < MIN_PX]


def test_no_shell_button_is_too_low():
    found = {p.name: small for p in sorted(SRC.glob('*.py'))
             if (small := small_buttons(p.read_text(encoding='utf-8')))}
    assert found == {}


@pytest.mark.parametrize('name, selector, sides', [
    ('notification_shade.py', 'button.shade-chevron', 'height width'),
    ('notification_shade.py', 'button.shade-text-btn', 'height width'),
    ('notification_shade.py', 'button.cal-header', 'height width'),
    ('shade_tiles.py', 'button.qa-glyph-btn', 'height width'),
    ('shade_tiles.py', 'button.qa-text-btn', 'height'),
    ('app_switcher.py', '.card-kill', 'height width'),
    ('first_boot.py', '.tz-list row', 'height'),
])
def test_known_targets(name, selector, sides):
    text = (SRC / name).read_text(encoding='utf-8')
    sizes = [size for sel, size in rules(text) if sel == selector]
    for side in sides.split():
        assert max(size.get(side, 0) for size in sizes) >= MIN_PX


def test_the_check_sees_a_small_button():
    css = 'button.x {{\n    min-height: 36px;\n}}\n'
    assert small_buttons(css) == ['button.x: 36px']
