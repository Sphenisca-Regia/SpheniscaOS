# SPDX-License-Identifier: MPL-2.0
"""The lock's glance view through the real LockScreen methods on stubs: the
15 s return from the PIN view, the wake guard, card taps and the sideways
dismiss, the emergency button gated on a modem, the battery and weather
line, and the config and backup keys behind them."""
import types

import pytest


def _ls():
    import lock_screen
    return lock_screen


class _Toggle:
    def __init__(self, on=False):
        self.on = on
        self.visible = True
        self.label = ''
        self.text = ''
        self.sensitive = True

    def set_reveal_child(self, on):
        self.on = bool(on)

    def get_reveal_child(self):
        return self.on

    def set_visible(self, on):
        self.visible = bool(on)

    def set_label(self, text):
        self.label = text

    def set_text(self, text):
        self.text = text

    def set_sensitive(self, on):
        self.sensitive = bool(on)


class _Card:
    def __init__(self, width=400):
        self.width = width
        self.margins = (0, 0)
        self.opacity = 1.0

    def get_width(self):
        return self.width

    def set_margin_start(self, px):
        self.margins = (px, self.margins[1])

    def set_margin_end(self, px):
        self.margins = (self.margins[0], px)

    def set_opacity(self, value):
        self.opacity = value


class _Gesture:
    def __init__(self):
        self.state = None

    def set_state(self, state):
        self.state = state


@pytest.fixture
def clock(monkeypatch):
    ls = _ls()
    now = types.SimpleNamespace(wall=1000.0, mono=0)
    monkeypatch.setattr(ls.time, 'time', lambda: now.wall)
    monkeypatch.setattr(ls.GLib, 'get_monotonic_time',
                        lambda: now.mono, raising=False)
    timers = []

    def _timeout(_secs, cb, *a):
        timers.append(cb)
        return len(timers)

    monkeypatch.setattr(ls.GLib, 'timeout_add_seconds', _timeout)
    monkeypatch.setattr(ls.GLib, 'source_remove', lambda _src: True)
    monkeypatch.setattr(ls.GLib, 'SOURCE_REMOVE', False, raising=False)
    monkeypatch.setattr(ls.GLib, 'SOURCE_CONTINUE', True, raising=False)
    # Sibling modules may leave lock_screen bound to a minimal fake Gtk.
    monkeypatch.setattr(ls.Gtk, 'EventSequenceState', types.SimpleNamespace(
        CLAIMED='claimed', DENIED='denied'), raising=False)
    now.timers = timers
    return now


def _lock(blanked=False):
    lock = types.SimpleNamespace(
        _pin='', _pin_revealer=_Toggle(), _swipe_hint=_Toggle(),
        _expanded=set(), _open_shade_after_unlock=False, _woke_at=0.0,
        _glance_src=None, _glance_since=0.0, _card_drag=None,
        _card_dragging=False, visible=True, refreshed=0, dismissed=[],
        swiped_up=0,
        app=types.SimpleNamespace(
            _display_mgr=types.SimpleNamespace(blanked=blanked)))
    lock.get_visible = lambda: lock.visible
    lock.get_application = lambda: lock.app
    lock._refresh_dots = lambda: None
    lock._set_clock_compact = lambda _on: None
    lock._refresh_notifications = lambda: setattr(
        lock, 'refreshed', lock.refreshed + 1)
    lock._on_dismiss_notification = lock.dismissed.append
    lock._swipe_up = lambda: setattr(lock, 'swiped_up', lock.swiped_up + 1)
    return lock


class TestGlanceReturn:
    def test_pin_view_returns_after_15s_idle(self, clock):
        ls = _ls()
        lock = _lock()
        lock._pin_revealer.on = True
        ls.LockScreen._start_glance_timer(lock)
        (tick,) = clock.timers
        clock.wall += 14
        assert tick() is True
        assert lock._pin_revealer.on is True
        clock.wall += 1
        assert tick() is False
        assert lock._pin_revealer.on is False
        assert lock._swipe_hint.visible is True

    def test_typing_restarts_the_count_and_idle_wipes_the_part_pin(
            self, clock):
        ls = _ls()
        lock = _lock()
        lock._pin_revealer.on = True
        ls.LockScreen._start_glance_timer(lock)
        (tick,) = clock.timers
        clock.wall += 10
        lock._pin = '12'
        ls.LockScreen._note_pin_activity(lock)
        clock.wall += 10
        assert tick() is True
        clock.wall += 5
        assert tick() is False
        assert lock._pin == ''

    def test_clock_going_back_counts_as_due(self, clock):
        ls = _ls()
        lock = _lock()
        lock._pin_revealer.on = True
        ls.LockScreen._start_glance_timer(lock)
        clock.wall -= 3600
        assert clock.timers[0]() is False
        assert lock._pin_revealer.on is False

    def test_no_timer_on_a_dark_screen(self, clock):
        ls = _ls()
        lock = _lock(blanked=True)
        ls.LockScreen._start_glance_timer(lock)
        assert clock.timers == []

    def test_timer_ends_once_the_pin_view_closed(self, clock):
        ls = _ls()
        lock = _lock()
        lock._pin_revealer.on = True
        ls.LockScreen._start_glance_timer(lock)
        lock._pin_revealer.on = False
        assert clock.timers[0]() is False
        assert lock._glance_src is None

    def test_show_glance_folds_cards_and_forgets_the_shade(self, clock):
        ls = _ls()
        lock = _lock()
        lock._expanded = {4}
        lock._open_shade_after_unlock = True
        ls.LockScreen._show_glance(lock)
        assert lock._expanded == set()
        assert lock._open_shade_after_unlock is False
        assert lock.refreshed == 1


class TestWakeGuard:
    def test_dark_screen_and_fresh_wake_only_wake(self, clock):
        ls = _ls()
        assert ls.LockScreen._touch_only_wakes(_lock(blanked=True))
        lock = _lock()
        lock._woke_at = clock.wall
        assert ls.LockScreen._touch_only_wakes(lock)
        clock.wall += 0.5
        assert not ls.LockScreen._touch_only_wakes(lock)

    def test_card_tap_in_the_guard_is_ignored(self, clock):
        ls = _ls()
        lock = _lock()
        lock._woke_at = clock.wall
        ls.LockScreen._on_card_tapped(lock, 4)
        assert lock._expanded == set()


class TestCards:
    def test_first_tap_expands_second_asks_for_the_pin(self, clock):
        ls = _ls()
        lock = _lock()
        ls.LockScreen._on_card_tapped(lock, 4)
        assert lock._expanded == {4}
        assert lock.refreshed == 1
        ls.LockScreen._on_card_tapped(lock, 4)
        assert lock._open_shade_after_unlock is True
        assert lock.swiped_up == 1

    def _drag(self, lock, card, moves, step_us=16_000, clock=None):
        ls = _ls()
        gesture = _Gesture()
        ls.LockScreen._on_card_drag_begin(lock, card)
        for dx, dy in moves:
            clock.mono += step_us
            ls.LockScreen._on_card_drag_update(lock, gesture, card, dx, dy)
        return gesture

    def test_sideways_past_35_percent_dismisses(self, clock):
        ls = _ls()
        lock = _lock()
        card = _Card(400)
        gesture = self._drag(lock, card, [(20, 2), (80, 3), (150, 4)],
                             step_us=200_000, clock=clock)
        assert gesture.state == ls.Gtk.EventSequenceState.CLAIMED
        assert lock._card_dragging is True
        assert card.margins == (150, 0)
        ls.LockScreen._on_card_drag_end(lock, card, 7, 150)
        assert lock.dismissed == [7]
        assert lock.refreshed == 1

    def test_short_slow_drag_springs_back(self, clock):
        ls = _ls()
        lock = _lock()
        card = _Card(400)
        self._drag(lock, card, [(-20, 0), (-60, 0)], step_us=300_000,
                   clock=clock)
        assert card.margins == (0, 60)
        ls.LockScreen._on_card_drag_end(lock, card, 7, -60)
        assert lock.dismissed == []
        assert card.margins == (0, 0) and card.opacity == 1.0

    def test_vertical_drag_is_left_to_the_unlock_swipe(self, clock):
        ls = _ls()
        lock = _lock()
        card = _Card(400)
        gesture = self._drag(lock, card, [(2, -20)], clock=clock)
        assert gesture.state == ls.Gtk.EventSequenceState.DENIED
        assert lock._card_dragging is False
        ls.LockScreen._on_card_drag_end(lock, card, 7, 200)
        assert lock.dismissed == []

    def test_card_without_an_id_cannot_be_dismissed(self, clock):
        ls = _ls()
        lock = _lock()
        card = _Card(400)
        self._drag(lock, card, [(50, 0), (300, 0)], clock=clock)
        ls.LockScreen._on_card_drag_end(lock, card, None, 300)
        assert lock.dismissed == []


class _Medical:
    def __init__(self, allowed=True, info=None):
        self.lock_screen_medical_id = allowed
        self.medical_id = info or {}


class TestEmergencyButton:
    def _lock(self, monkeypatch, presence, medical=None):
        ls = _ls()
        monkeypatch.setattr(ls.LockScreen, '_modem_presence',
                            lambda _self: presence)
        lock = _lock()
        lock._emergency_btn = _Toggle()
        lock._config = medical or _Medical()
        return lock

    @pytest.mark.parametrize('presence', ['yes', 'unknown'])
    def test_shown_with_a_modem_or_when_unsure(self, monkeypatch, presence):
        ls = _ls()
        lock = self._lock(monkeypatch, presence)
        ls.LockScreen._refresh_emergency_button(lock)
        assert lock._emergency_btn.visible
        assert lock._emergency_btn.label == 'Emergency'

    def test_no_modem_and_no_medical_info_hides_it(self, monkeypatch):
        ls = _ls()
        lock = self._lock(monkeypatch, 'no')
        ls.LockScreen._refresh_emergency_button(lock)
        assert not lock._emergency_btn.visible

    def test_no_modem_with_medical_info_offers_it(self, monkeypatch):
        ls = _ls()
        lock = self._lock(monkeypatch, 'no',
                          _Medical(info={'blood_type': 'O+'}))
        ls.LockScreen._refresh_emergency_button(lock)
        assert lock._emergency_btn.visible
        assert lock._emergency_btn.label == 'Medical info'

    def test_medical_hidden_from_the_lock_hides_it(self, monkeypatch):
        ls = _ls()
        lock = self._lock(monkeypatch, 'no',
                          _Medical(False, {'blood_type': 'O+'}))
        ls.LockScreen._refresh_emergency_button(lock)
        assert not lock._emergency_btn.visible

    def test_no_modem_tap_opens_medical_not_the_dialer(self, monkeypatch):
        ls = _ls()
        lock = self._lock(monkeypatch, 'no',
                          _Medical(info={'blood_type': 'O+'}))
        opened = []
        lock.open_emergency = lambda: opened.append('dialer')
        lock._on_emg_medical = lambda _btn: opened.append('medical')
        monkeypatch.setattr(ls.LockScreen, '_refresh_medical_visibility',
                            lambda _self: None)
        ls.LockScreen._on_emergency_btn(lock, None)
        assert opened == ['medical']

    def test_modem_tap_opens_the_dialer(self, monkeypatch):
        ls = _ls()
        lock = self._lock(monkeypatch, 'yes')
        opened = []
        lock.open_emergency = lambda: opened.append('dialer')
        ls.LockScreen._on_emergency_btn(lock, None)
        assert opened == ['dialer']


class TestModemPresence:
    def _monitor(self, monkeypatch, modems=(), vanished=False,
                 listed=False):
        import modem_monitor
        mon = types.SimpleNamespace(
            _modems={p: set() for p in modems}, _mm_vanished=vanished,
            _listed=listed)
        monkeypatch.setattr(modem_monitor, '_last_monitor', mon)
        return modem_monitor

    def test_states(self, monkeypatch):
        import modem_monitor
        monkeypatch.setattr(modem_monitor, '_last_monitor', None)
        assert modem_monitor.modem_presence() == 'unknown'
        assert self._monitor(monkeypatch).modem_presence() == 'unknown'
        assert self._monitor(monkeypatch, listed=True).modem_presence() \
            == 'no'
        assert self._monitor(monkeypatch, vanished=True).modem_presence() \
            == 'no'
        assert self._monitor(monkeypatch, modems=['/m/0'],
                             listed=True).modem_presence() == 'yes'


class TestGlanceStatus:
    def test_battery_and_weather_hide_when_empty(self, monkeypatch):
        import system_status
        ls = _ls()
        lock = _lock()
        lock._battery_label = _Toggle()
        lock._weather_label = _Toggle()
        lock._get_weather = lambda: '12° Rain'
        monkeypatch.setattr(system_status, 'battery_label', lambda: '84%')
        ls.LockScreen._refresh_glance_status(lock)
        assert lock._battery_label.text == '84%'
        assert lock._battery_label.visible
        assert lock._weather_label.visible
        lock._get_weather = lambda: ''
        monkeypatch.setattr(system_status, 'battery_label', lambda: '')
        ls.LockScreen._refresh_glance_status(lock)
        assert not lock._battery_label.visible
        assert not lock._weather_label.visible

    def test_weather_errors_hide_the_line(self, monkeypatch):
        import system_status
        ls = _ls()
        lock = _lock()
        lock._weather_label = _Toggle()

        def _boom():
            raise OSError('cache')

        lock._get_weather = _boom
        monkeypatch.setattr(system_status, 'battery_label', lambda: '')
        ls.LockScreen._refresh_glance_status(lock)
        assert not lock._weather_label.visible


class TestConfigKeys:
    def _cfg(self, **data):
        import config
        cfg = config.ShellConfig.__new__(config.ShellConfig)
        cfg.data = dict(data)
        return cfg

    @staticmethod
    def _payload(tmp_path, monkeypatch, **changes):
        import backup
        import config
        monkeypatch.setenv('HOME', str(tmp_path / 'home'))
        payload = backup.export_backup(config.ShellConfig())
        payload.update(changes)
        return payload

    @pytest.mark.parametrize('mode', ['summary', 'full', 'private',
                                      'count', 'off'])
    def test_every_privacy_mode_is_kept(self, mode):
        assert self._cfg(lock_screen_notifications=mode) \
            .lock_screen_notifications == mode

    def test_unknown_mode_reads_as_summary(self):
        assert self._cfg(lock_screen_notifications='banners') \
            .lock_screen_notifications == 'summary'
        assert self._cfg().lock_screen_notifications == 'summary'

    def test_modes_match_lock_glance(self):
        import config
        import lock_glance
        assert config.LOCK_NOTIFICATION_MODES == lock_glance.PRIVACY_MODES

    def test_fingerprint_sensor(self):
        assert self._cfg().fingerprint_sensor is None
        assert self._cfg(fingerprint_sensor='None').fingerprint_sensor \
            == 'none'
        assert self._cfg(fingerprint_sensor='board').fingerprint_sensor \
            is None
        assert self._cfg(fingerprint_sensor=[1]).fingerprint_sensor is None
        spot = {'x': 0.5, 'y': 0.8}
        assert self._cfg(fingerprint_sensor=spot).fingerprint_sensor == spot

    def test_defaults_carry_the_new_keys(self):
        import config
        assert config.DEFAULT_CONFIG['fingerprint_sensor'] is None

    def test_sensor_stays_out_of_backups(self, tmp_path, monkeypatch):
        # Where the sensor sits belongs to the phone, not the person.
        payload = self._payload(tmp_path, monkeypatch)
        assert 'fingerprint_sensor' not in payload

    @pytest.mark.parametrize('mode', ['full', 'private'])
    def test_backup_accepts_the_new_modes(self, mode, tmp_path,
                                          monkeypatch):
        import backup
        payload = self._payload(tmp_path, monkeypatch,
                                lock_screen_notifications=mode)
        assert backup.validate_backup(payload)[0] is True
