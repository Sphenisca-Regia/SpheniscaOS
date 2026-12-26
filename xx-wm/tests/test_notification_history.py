# SPDX-License-Identifier: MPL-2.0
"""The shade's rows across a shell restart (notification_history.py)."""
import json
import stat
from datetime import datetime
from types import SimpleNamespace

import pytest

import notification_history as nh
from config import ShellConfig

NOW = 1_800_000_000.0


def _notif(nid=1, age_h=0.0, hints=None, **text):
    row = {'app_name': 'Mail', 'summary': 's', 'body': 'b',
           'desktop_entry': 'org.mail'} | text
    return SimpleNamespace(
        id=nid, hints=hints or {}, actions=[('default', 'Open', None)],
        timestamp=datetime.fromtimestamp(NOW - age_h * 3600), **row)


def test_round_trip_keeps_order_text_and_time():
    rows = nh.to_records([_notif(2, 1, summary='new'),
                          _notif(1, 2, summary='old')], 24, NOW)
    back = nh.parse(json.dumps({'version': 1, 'rows': rows}), 24, NOW)
    assert [r['summary'] for r in back] == ['new', 'old']
    assert nh.restored_time(back[0]).timestamp() == NOW - 3600
    assert 'actions' not in back[0]


@pytest.mark.parametrize('notif', [
    _notif(hints={'transient': True}),
    _notif(hints={'resident': True}),
    _notif(999901),
    _notif(age_h=25),
])
def test_never_written(notif):
    assert nh.to_records([notif], 24, NOW, frozenset({999901})) == []


def test_bounded():
    rows = nh.to_records([_notif(i) for i in range(150)], 24, NOW)
    assert len(rows) == nh.MAX_ROWS
    text = json.dumps({'rows': rows * 2})
    assert len(nh.parse(text, 24, NOW)) == nh.MAX_ROWS


@pytest.mark.parametrize('text', [
    '', 'null', '[]', '{"rows": 3}', '{"rows": [1, {}, {"time": "x"}]}',
    '{"rows": [{"time": NaN}]}', '{"rows": [{"time": true}]}',
    json.dumps({'rows': [{'time': NOW, 'summary': 5}]}),
    json.dumps({'rows': [{'time': NOW - 90000}]}),
])
def test_malformed_or_old_is_skipped(text):
    assert nh.parse(text, 24, NOW) == []


def test_a_time_in_the_future_counts_as_now():
    back = nh.parse(json.dumps({'rows': [{'time': 9e99}]}), 24, NOW)
    assert back[0]['time'] == NOW


def test_store_writes_the_last_rows_privately(tmp_path):
    path = tmp_path / 'state' / 'notifications.json'
    store = nh.NotificationHistory(path, delay=30)
    store.save([{'summary': 'first'}])
    store.save([{'summary': 'last'}])
    store.flush()
    assert json.loads(path.read_text())['rows'] == [{'summary': 'last'}]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    # A later save starts a new writer.
    store.save([])
    store.flush()
    assert not path.exists()


def test_zero_hours_removes_the_file(tmp_path):
    path = tmp_path / 'notifications.json'
    path.write_text('{"rows": []}')
    store = nh.NotificationHistory(path, delay=30)
    assert store.load(0) == []
    store.flush()
    assert not path.exists()


@pytest.mark.parametrize('value, hours', [
    (24, 24), (0, 0), (168, 168), (169, 24), (-1, 24), (True, 24),
    ('12', 24), (None, 24)])
def test_config_key(value, hours):
    config = ShellConfig.__new__(ShellConfig)
    config.data = {'notification_history_hours': value}
    assert config.notification_history_hours == hours


class _Shade:
    """The shade's list logic without a display."""

    def __new__(cls, hours=24):
        import notification_shade
        shade = SimpleNamespace()
        methods = notification_shade.NotificationShade
        for name in ('attach_history', '_save_history', 'add_notification',
                     'dismiss', '_drop_rows', '_row_map', 'clear_all',
                     '_notify_daemon_of_dismissal', '_sync_rows'):
            setattr(shade, name, getattr(methods, name).__get__(shade))
        shade._config = SimpleNamespace(notification_history_hours=hours)
        shade._notifications = []
        shade._make_row = lambda notif: SimpleNamespace(notif=notif)
        shade.list_box = SimpleNamespace(
            insert=lambda *_a: None, append=lambda *_a: None,
            remove=lambda *_a: None)
        shade.closed = []
        shade._notif_daemon = SimpleNamespace(
            close_from_shell=shade.closed.append)
        return shade


def test_rows_survive_a_restart_and_do_not_collide(tmp_path):
    path = tmp_path / 'notifications.json'
    store = nh.NotificationHistory(path, delay=30)
    shade = _Shade()
    shade.attach_history(store)
    shade.add_notification(1, 'Mail', 'one', 'body', 'org.mail')
    shade.add_notification(2, 'Mail', 'two', '')
    store.flush()

    store = nh.NotificationHistory(path, delay=30)
    after = _Shade()
    after.attach_history(store)
    assert [n.summary for n in after._notifications] == ['two', 'one']
    # The daemon starts at 1 again: a new row replaces no restored one.
    after.add_notification(1, 'Chat', 'three', '')
    assert [n.summary for n in after._notifications] == [
        'three', 'two', 'one']
    # Dismissing a restored row says nothing to the daemon, and it is gone
    # from the file.
    after.dismiss(after._notifications[1].id)
    assert after.closed == []
    store.flush()
    assert [r['summary'] for r in json.loads(path.read_text())['rows']] == [
        'three', 'one']
    after.clear_all()
    assert after.closed == [1]
    store.flush()
    assert not path.exists()
