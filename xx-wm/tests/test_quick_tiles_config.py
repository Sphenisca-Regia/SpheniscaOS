# SPDX-License-Identifier: MPL-2.0
"""The shade's tile layout in config.json: quick_tiles and
quick_tiles_page_size, their silent migration and their backup path."""
import copy
import json

import pytest

import shade_model
from backup import export_backup, restore_backup, validate_backup
from config import DEFAULT_CONFIG, ShellConfig, migrate_quick_tiles


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    return tmp_path / 'home'


def _config_file(home):
    return home / '.config' / 'xx-wm' / 'config.json'


def test_defaults():
    assert DEFAULT_CONFIG['quick_tiles'] is None
    assert DEFAULT_CONFIG['quick_tiles_page_size'] == shade_model.PAGE_SIZE


def test_unset_reads_as_builtin_order(home):
    cfg = ShellConfig()
    assert cfg.quick_tiles == list(shade_model.DEFAULT_LAYOUT)
    assert cfg.quick_tiles_page_size == 8


def test_migration_seeds_once_and_saves(home):
    cfg = ShellConfig()
    assert migrate_quick_tiles(cfg) is True
    cfg.save_now()
    on_disk = json.loads(_config_file(home).read_text())
    assert on_disk['quick_tiles'] == list(shade_model.DEFAULT_LAYOUT)
    assert migrate_quick_tiles(cfg) is False


def test_migration_keeps_a_user_layout_even_empty(home):
    cfg = ShellConfig()
    cfg.data['quick_tiles'] = []
    assert migrate_quick_tiles(cfg) is False
    assert cfg.quick_tiles == []
    cfg.data['quick_tiles'] = ['torch', 'wifi']
    assert migrate_quick_tiles(cfg) is False
    assert cfg.quick_tiles == ['torch', 'wifi']


def test_migration_replaces_a_non_list(home):
    cfg = ShellConfig()
    cfg.data['quick_tiles'] = 'wifi'
    assert migrate_quick_tiles(cfg) is True
    assert cfg.data['quick_tiles'] == list(shade_model.DEFAULT_LAYOUT)


def test_migration_tolerates_odd_config_objects():
    assert migrate_quick_tiles(object()) is False


def test_set_sanitizes_and_persists(home):
    cfg = ShellConfig()
    cfg.set_quick_tiles(['torch', 'bogus', 'wifi', 'torch'])
    cfg.save_now()
    assert ShellConfig().quick_tiles == ['torch', 'wifi']


def test_scalar_on_disk_is_ignored(home):
    path = _config_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'quick_tiles': 'wifi bt',
                                'quick_tiles_page_size': 'big'}))
    cfg = ShellConfig()
    assert cfg.quick_tiles == list(shade_model.DEFAULT_LAYOUT)
    assert cfg.quick_tiles_page_size == 8


@pytest.mark.parametrize('value,expected', [(6, 6), (0, 2), (40, 12), (None, 8)])
def test_page_size_clamped(home, value, expected):
    cfg = ShellConfig()
    cfg.data['quick_tiles_page_size'] = value
    assert cfg.quick_tiles_page_size == expected


def test_backup_round_trip(home, tmp_path, monkeypatch):
    cfg = ShellConfig()
    cfg.set_quick_tiles(['dnd', 'wifi'])
    cfg.data['quick_tiles_page_size'] = 6
    payload = export_backup(cfg)
    assert payload['quick_tiles'] == ['dnd', 'wifi']
    monkeypatch.setenv('HOME', str(tmp_path / 'other'))
    fresh = ShellConfig()
    assert restore_backup(fresh, copy.deepcopy(payload))
    assert fresh.quick_tiles == ['dnd', 'wifi']
    assert fresh.quick_tiles_page_size == 6


def test_backup_rejects_a_bad_layout(home):
    payload = export_backup(ShellConfig())
    payload['quick_tiles'] = 'wifi'
    ok, msg = validate_backup(payload)
    assert not ok and 'quick_tiles' in msg
    payload['quick_tiles'] = ['wifi', 3]
    assert not validate_backup(payload)[0]
    payload['quick_tiles'] = None
    assert validate_backup(payload)[0]
