# SPDX-License-Identifier: MPL-2.0
"""Settings › Fingerprint: hardware gating, the PIN gate in front of every
change, enrolment progress and removal (settings_fingerprint)."""
from types import SimpleNamespace

import pytest

import fprint_client
import settings_fingerprint as sf


class _Row(SimpleNamespace):
    pass


class _Card:
    def __init__(self):
        self.rows = []
        self.visible = True


@pytest.fixture
def fake_ui(monkeypatch):
    """settings_ui stand-ins that record what the card shows."""
    ui = sf.ui

    def action_row(title, label, callback, subtitle=''):
        return _Row(kind='action', title=title, label=label,
                    callback=callback, subtitle=subtitle)

    def nav_row(title, subtitle='', on_activate=None):
        return _Row(kind='nav', title=title, subtitle=subtitle,
                    callback=on_activate)

    def note_row(text):
        return _Row(kind='note', title=text, subtitle='')

    def fill(card, rows, hide_empty=False):
        card.rows = list(rows)
        if hide_empty:
            card.visible = bool(rows)

    def set_subtitle(row, text):
        if row is not None:
            row.subtitle = text

    note = SimpleNamespace(text='')
    monkeypatch.setattr(ui, 'action_row', action_row)
    monkeypatch.setattr(ui, 'nav_row', nav_row)
    monkeypatch.setattr(ui, 'note_row', note_row)
    monkeypatch.setattr(ui, 'fill', fill)
    monkeypatch.setattr(ui, 'set_subtitle', set_subtitle)
    monkeypatch.setattr(ui, 'say', lambda n, text: setattr(n, 'text', text))
    monkeypatch.setattr(ui, 'group',
                        lambda title, rows=(), note=None: ['cap', _Card(),
                                                           note_box])
    note_box = note
    return note


class _FakeEnroll:
    made = []

    def __init__(self, conn, finger, on_event):
        self.conn, self.finger, self.on_event = conn, finger, on_event
        self.started = self.cancelled = False
        _FakeEnroll.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def fp(monkeypatch, fake_ui):
    """A fprintd with ``state['fingers']`` enrolled (None: no device)."""
    state = {'fingers': [], 'kind': 'no-device', 'deleted': [],
             'delete_result': (True, None), 'asked': []}
    bus = object()
    monkeypatch.setattr(fprint_client, 'system_bus', lambda done: done(bus))

    def list_fingers(conn, done):
        assert conn is bus
        if state['fingers'] is None:
            done(None, state['kind'])
        else:
            done(list(state['fingers']), None)

    def delete_finger(conn, finger, done):
        state['deleted'].append(finger)
        ok, kind = state['delete_result']
        if ok:
            state['fingers'].remove(finger)
        done(ok, kind)

    def delete_all(conn, done):
        state['deleted'].append('*')
        state['fingers'] = []
        done(True, None)

    monkeypatch.setattr(fprint_client, 'list_fingers', list_fingers)
    monkeypatch.setattr(fprint_client, 'delete_finger', delete_finger)
    monkeypatch.setattr(fprint_client, 'delete_all', delete_all)
    _FakeEnroll.made = []
    monkeypatch.setattr(fprint_client, 'Enroll', _FakeEnroll)
    timers = []
    monkeypatch.setattr(sf, '_add_timer',
                        lambda s, fn: timers.append(fn) or len(timers))
    monkeypatch.setattr(sf, '_drop_timer', lambda _src: None)

    import settings_lock

    def ask_pin(win, anchor, title, commit, on_ok):
        state['asked'].append(title)
        if state.get('pin_ok', True):
            on_ok()

    monkeypatch.setattr(settings_lock, 'ask_pin', ask_pin)
    statuses = []
    win = SimpleNamespace(config=SimpleNamespace(pin_hash='h'),
                          _show_status=statuses.append)
    section = sf.FingerprintSection()
    state.update(win=win, section=section, note=fake_ui, timers=timers,
                 statuses=statuses)

    def build():
        built = section.build(win)
        state['card'] = built[1]
        return built[1]

    state['build'] = build
    return state


def _titles(card):
    return [row.title for row in card.rows]


class TestPlanRows:
    def test_no_device_hides(self):
        assert sf.plan_rows('no-device', [], True, False) == []

    def test_loading_and_error_are_notes(self):
        assert sf.plan_rows('loading', [], True, False)[0][0] == 'note'
        assert sf.plan_rows('error', [], True, False)[0][0] == 'note'

    def test_no_pin_means_no_adding(self):
        rows = sf.plan_rows('ready', [], False, False)
        assert rows == [('add', 'Set a PIN first')]

    def test_every_finger_added(self):
        rows = sf.plan_rows('ready', list(fprint_client.FINGERS), True, False)
        assert ('add', 'Every finger is added') in rows
        assert ('remove-all', '') in rows

    def test_one_finger_has_no_remove_all(self):
        rows = sf.plan_rows('ready', ['right-thumb'], True, False)
        assert rows[0] == ('finger', 'right-thumb')
        assert ('remove-all', '') not in rows

    def test_enrolling_shows_only_progress(self):
        assert sf.plan_rows('ready', ['x'], True, True) == [('enrolling', '')]

    def test_stage_text(self):
        assert sf.stage_text(3, 12).startswith('3 of 12 · ')
        assert sf.stage_text(0, 0) == fprint_client.enroll_prompt(0, 0)


class TestSection:
    def test_hidden_without_a_sensor(self, fp):
        fp['fingers'] = None
        card = fp['build']()
        assert card.rows == [] and card.visible is False

    def test_hidden_with_the_conftest_bus(self, fake_ui, monkeypatch):
        # The shared fixture's absent system bus: no device, no rows.
        monkeypatch.setattr(fprint_client, 'system_bus',
                            lambda done: done(None))
        section = sf.FingerprintSection()
        card = section.build(SimpleNamespace(
            config=SimpleNamespace(pin_hash='h')))[1]
        assert card.visible is False

    def test_lists_fingers(self, fp):
        fp['fingers'] = ['right-index-finger', 'left-thumb']
        card = fp['build']()
        assert _titles(card) == ['Right index finger', 'Left thumb',
                                 sf.ADD_TITLE, 'All fingerprints']

    def test_add_asks_for_the_pin_then_enrols_the_next_finger(self, fp):
        fp['fingers'] = ['right-index-finger']
        card = fp['build']()
        add = [r for r in card.rows if r.title == sf.ADD_TITLE][0]
        add.callback(add)
        assert fp['asked'] == [sf.ADD_TITLE]
        op = _FakeEnroll.made[-1]
        assert op.started and op.finger == 'left-index-finger'
        assert _titles(card) == ['Adding left index finger']

    def test_wrong_pin_never_enrols(self, fp):
        fp['pin_ok'] = False
        card = fp['build']()
        add = card.rows[-1]
        add.callback(add)
        assert _FakeEnroll.made == []

    def test_no_pin_never_asks(self, fp):
        fp['win'].config.pin_hash = None
        card = fp['build']()
        add = card.rows[-1]
        assert add.subtitle == 'Set a PIN first'
        add.callback(add)
        assert fp['asked'] == [] and _FakeEnroll.made == []
        assert 'PIN' in fp['note'].text

    def test_progress_and_success(self, fp):
        card = fp['build']()
        card.rows[-1].callback(card.rows[-1])
        op = _FakeEnroll.made[-1]
        row = card.rows[0]
        op.on_event('ready', 10)
        assert row.subtitle.startswith('0 of 10')
        op.on_event('stage', (6, 10))
        assert row.subtitle.startswith('6 of 10 · Now the edges')
        op.on_event('retry', 'Press your whole finger on the sensor')
        assert row.subtitle == 'Press your whole finger on the sensor'
        fp['fingers'].append(op.finger)
        op.on_event('done', (True, 'enroll-completed'))
        assert fp['note'].text == 'Fingerprint added.'
        assert fp['statuses'] == ['Fingerprint added']
        assert _titles(card)[0] == 'Right index finger'

    def test_failure_text(self, fp):
        card = fp['build']()
        card.rows[-1].callback(card.rows[-1])
        _FakeEnroll.made[-1].on_event('done', (False, 'enroll-duplicate'))
        assert fp['note'].text == 'That fingerprint is already added'
        assert _titles(card)[-1] == sf.ADD_TITLE

    def test_cancel_and_idle_stop(self, fp):
        card = fp['build']()
        card.rows[-1].callback(card.rows[-1])
        op = _FakeEnroll.made[-1]
        card.rows[0].callback(card.rows[0])
        assert op.cancelled
        assert _titles(card)[-1] == sf.ADD_TITLE
        card.rows[-1].callback(card.rows[-1])
        op2 = _FakeEnroll.made[-1]
        fp['timers'][-1]()
        assert op2.cancelled and 'two minutes' in fp['note'].text

    def test_remove_one_asks_for_the_pin(self, fp):
        fp['fingers'] = ['right-thumb', 'left-thumb']
        card = fp['build']()
        card.rows[0].callback(card.rows[0])
        assert fp['asked'] == ['Remove right thumb']
        assert fp['deleted'] == ['right-thumb']
        assert _titles(card)[0] == 'Left thumb'

    def test_remove_all(self, fp):
        fp['fingers'] = ['right-thumb', 'left-thumb']
        card = fp['build']()
        card.rows[-1].callback(card.rows[-1])
        assert fp['deleted'] == ['*']
        assert _titles(card) == [sf.ADD_TITLE]

    def test_old_fprintd_with_one_finger_falls_back_once(self, fp):
        fp['fingers'] = ['right-thumb']
        fp['delete_result'] = (False, 'unsupported')
        card = fp['build']()
        card.rows[0].callback(card.rows[0])
        assert fp['deleted'] == ['right-thumb', '*']
        assert fp['note'].text == 'Fingerprint removed.'

    def test_old_fprintd_with_two_fingers_says_so(self, fp):
        fp['fingers'] = ['right-thumb', 'left-thumb']
        fp['delete_result'] = (False, 'unsupported')
        card = fp['build']()
        card.rows[0].callback(card.rows[0])
        assert fp['deleted'] == ['right-thumb']
        assert 'every fingerprint' in fp['note'].text


def test_registered_on_the_privacy_page():
    import settings_page
    keys = [key for key, _cls in settings_page.SETTINGS_SECTIONS]
    assert keys.index('fingerprint') == keys.index('lock') + 1
    assert settings_page.category_for('fingerprint') == 'privacy'
    assert 'fingerprint' in settings_page._SETTINGS_SECTION_KEYS
