# SPDX-License-Identifier: MPL-2.0
"""Hidden text fields tell the keyboard they are secret.

``set_visibility(False)`` only hides the text on screen. The on-screen
keyboard goes by the input purpose, and learns words typed into a field
that does not say it holds a password or a PIN.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = ('PASSWORD', 'PIN')


def _sources():
    for folder in ('common/xx_ui', 'txxt/src', 'xx-*/src', 'xx-wm/launcher/src'):
        for base in ROOT.glob(folder):
            yield from base.rglob('*.py')


def _name(node) -> str:
    return ast.unparse(node)


def _unmarked(source: str) -> list[str]:
    """Hidden fields in ``source`` with no secret purpose, per function."""
    tree = ast.parse(source)
    found = []
    functions = [node for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for function in functions:
        hidden, marked = {}, set()
        for node in ast.walk(function):
            if isinstance(node, ast.Assign) and any(
                    f'InputPurpose.{kind}' in _name(node.value)
                    for kind in SECRET):
                marked.update(_name(target) for target in node.targets)
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute) and node.args):
                continue
            field, argument = _name(node.func.value), _name(node.args[0])
            if node.func.attr == 'set_visibility' and argument == 'False':
                hidden[field] = node.lineno
            elif node.func.attr == 'set_input_purpose' and (
                    argument == 'purpose'
                    or any(f'InputPurpose.{kind}' in argument
                           for kind in SECRET)):
                marked.add(field)
        found += [f'{line}: {field}' for field, line in hidden.items()
                  if field not in marked]
    return found


def test_the_scan_finds_an_unmarked_field():
    source = ('def build():\n'
              '    entry = widgets.text_entry("Password"{})\n'
              '    entry.set_visibility(False)\n')
    assert _unmarked(source.format('')) == ['3: entry']
    assert _unmarked(source.format(', Gtk.InputPurpose.DIGITS')) == ['3: entry']
    assert _unmarked(source.format(', Gtk.InputPurpose.PASSWORD')) == []


def test_hidden_fields_are_marked_secret():
    files = list(_sources())
    if not any('xx-auth' in str(path) for path in files):
        pytest.skip('the apps are not next to common/')
    unmarked = [f'{path.relative_to(ROOT)}:{hit}' for path in files
                for hit in _unmarked(path.read_text(encoding='utf-8'))]
    assert unmarked == []
