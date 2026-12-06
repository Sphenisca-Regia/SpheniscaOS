# SPDX-License-Identifier: MPL-2.0
"""Lock screen lifecycle: fingerprint verify (fprintd over D-Bus, a fake
Verify here) only on a lit, visible lock, only on a match and only while
the FingerprintGate allows; lockout state failures fail closed and are
logged; the clock tick runs only while the lock is shown; unlock wipes the
PIN; a dark screen goes back to the glance."""
import inspect
import logging
import types

import pytest


def _ls():
    # Imported lazily: sibling test modules stub sys.modules['gi'] during
    # collection; conftest restores the real bindings before tests run.
    import lock_screen
    return lock_screen


class _Label:
    def __init__(self, text=''):
        self.text = text

    def set_text(self, text):
        self.text = text

    def set_label(self, text):
        self.text = text

    def add_css_class(self, _name):
        pass

    def remove_css_class(self, _name):
        pass


class _Key:
    def __init__(self):
        self.sensitive = True

    def set_sensitive(self, value):
        self.sensitive = bool(value)


class _Toggle:
    def __init__(self, on=False):
        self.on = on
        self.visible = True

    def set_reveal_child(self, on):
        self.on = bool(on)

    def get_reveal_child(self):
        return self.on

    def set_visible(self, on):
        self.visible = bool(on)


class _Config:
    clock_24h = True

    def __init__(self, fails=0, until=0.0, read_error=None,
                 write_error=None, clear_error=None):
        self.fails = fails
        self.until = until
        self.read_error = read_error
        self.write_error = write_error
        self.clear_error = clear_error
        self.writes = []
        self.cleared = 0

    def get_lockout_state(self):
        if self.read_error:
            raise self.read_error
        return (self.fails, self.until)

    def get_lockout_start(self):
        return 0.0

    def set_lockout_state(self, fails, until, start=None):
        if self.write_error:
            raise self.write_error
        self.writes.append((fails, until))

    def clear_lockout_state(self):
        if self.clear_error:
            raise self.clear_error
        self.cleared += 1


_BOUND = (
    '_unlock', '_start_lockout', '_tick_lockout', '_set_keypad_sensitive',
    '_refresh_dots', '_shake', '_persist_lockout_state', '_update_fp_hint',
    '_refresh_clock', '_tick_clock',
)


def _gate(pin=True, fails=0):
    """A FingerprintGate with no state file: PIN entered (or not) this
    boot, ``fails`` misses so far."""
    import fprint_client
    gate = fprint_client.FingerprintGate(path='', boot_id='test-boot')
    if pin:
        gate.note_pin()
    for _ in range(fails):
        gate.note_no_match()
    return gate


def _lock(config=None, blanked=False, fp=True):
    ls = _ls()
    lock = types.SimpleNamespace(
        _config=config or _Config(), _pin='', _fail_count=0,
        _lockout_src=None, _fp_running=False, _open_shade_after_unlock=False,
        dots_label=_Label(), error_label=_Label(), lockout_label=_Label(),
        _fp_hint=_Label(), clock_label=_Label(), date_label=_Label(),
        _keypad_btns=[_Key() for _ in range(3)],
        _pin_revealer=_Toggle(), _swipe_hint=_Toggle(), _expanded=set(),
        _fp_gate=_gate(), _fp_op=None, _fp_gen=0,
        visible=True, unlocked=0, verifies=0, glance_shown=0,
        app=types.SimpleNamespace(
            _display_mgr=types.SimpleNamespace(blanked=blanked)))
    lock.get_visible = lambda: lock.visible
    lock.set_visible = lambda v: setattr(lock, 'visible', bool(v))
    lock.get_application = lambda: lock.app
    lock._on_unlock = lambda: setattr(lock, 'unlocked', lock.unlocked + 1)
    lock._on_open_shade = lambda: None
    lock._fp_available = lambda: fp
    lock._fit_keypad_to_screen = lambda: None
    lock.refresh_fp_state = lambda: None
    lock._set_clock_compact = lambda _on: None
    lock._refresh_notifications = lambda: setattr(
        lock, 'glance_shown', lock.glance_shown + 1)
    for name in _BOUND:
        if hasattr(ls.LockScreen, name):
            setattr(lock, name, types.MethodType(
                getattr(ls.LockScreen, name), lock))
    if hasattr(ls.LockScreen, 'try_fingerprint_unlock'):
        lock.try_fingerprint_unlock = types.MethodType(
            ls.LockScreen.try_fingerprint_unlock, lock)
    return lock


@pytest.fixture
def glib(monkeypatch):
    ls = _ls()
    rec = types.SimpleNamespace(timeouts=[], removed=[], idle=[], next=100)

    def _timeout(_secs, cb, *a):
        rec.next += 1
        rec.timeouts.append((rec.next, cb))
        return rec.next

    monkeypatch.setattr(ls.GLib, 'timeout_add', _timeout)
    monkeypatch.setattr(ls.GLib, 'timeout_add_seconds', _timeout)
    monkeypatch.setattr(ls.GLib, 'source_remove',
                        lambda src: rec.removed.append(src) or True)
    monkeypatch.setattr(ls.GLib, 'idle_add',
                        lambda cb, *a: rec.idle.append((cb, a)) or 1)
    # Sibling modules may bind lock_screen to a minimal fake GLib.
    monkeypatch.setattr(ls.GLib, 'get_monotonic_time', lambda: 0,
                        raising=False)
    monkeypatch.setattr(ls.GLib, 'SOURCE_REMOVE', False, raising=False)
    monkeypatch.setattr(ls.GLib, 'SOURCE_CONTINUE', True, raising=False)
    import ticker
    rec.ticker = ticker.Ticker(timeout_add=lambda _ms, _cb: 1,
                               source_remove=lambda _src: None)
    monkeypatch.setattr(ticker, '_TICKER', rec.ticker)
    return rec


@pytest.fixture
def threads(monkeypatch):
    ls = _ls()
    started = []

    def _thread(*_a, **kw):
        return types.SimpleNamespace(start=lambda: started.append(kw))

    monkeypatch.setattr(ls.threading, 'Thread', _thread)
    return started


# ---------------------------------------------------------------- clock

class TestClockTick:
    def test_construction_registers_no_tick(self):
        src = inspect.getsource(_ls().LockScreen.__init__)
        assert '_tick_clock' not in src

    def test_shown_starts_one_tick(self, glib, threads):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.on_shown(lock)
        ls.LockScreen.on_shown(lock)
        ticks = [job for job in glib.ticker._jobs.values()
                 if job.fn == lock._tick_clock]
        assert len(ticks) == 1
        assert lock._clock_src is not None

    def test_tick_is_once_a_minute_on_the_minute(self, glib, threads):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.on_shown(lock)
        job = glib.ticker._jobs[lock._clock_src]
        assert job.period == 60 and job.align
        assert [t for t in glib.timeouts if t[1] == lock._tick_clock] == []

    def test_shown_on_dark_screen_starts_no_tick(self, glib, threads):
        ls = _ls()
        lock = _lock(blanked=True)
        ls.LockScreen.on_shown(lock)
        assert glib.timeouts == []
        assert len(glib.ticker) == 0

    def test_unlock_stops_tick(self, glib, threads):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.on_shown(lock)
        src = lock._clock_src
        lock._unlock()
        assert not glib.ticker.has(src)
        assert lock._clock_src is None

    def test_blank_stops_and_wake_restarts_tick(self, glib, threads):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.on_shown(lock)
        src = lock._clock_src
        ls.LockScreen.on_blank_changed(lock, True)
        assert not glib.ticker.has(src)
        ls.LockScreen.on_blank_changed(lock, False)
        assert lock._clock_src is not None and lock._clock_src != src

    def test_tick_stops_itself_once_hidden(self, glib, threads):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.on_shown(lock)
        assert lock._tick_clock() is True
        lock.visible = False
        assert lock._tick_clock() is False
        assert lock._clock_src is None


# ---------------------------------------------------------------- PIN buffer

class TestUnlockWipesPin:
    def test_unlock_clears_buffer_and_dots(self, glib, threads):
        lock = _lock()
        lock._pin = '1234'
        lock.dots_label.set_text('●●●●')
        lock._unlock()
        assert lock._pin == ''
        assert lock.dots_label.text == ''


# ---------------------------------------------------------------- lockout

class TestLockoutFailsClosed:
    def test_unreadable_state_arms_lockout(self, glib, caplog):
        ls = _ls()
        lock = _lock(_Config(read_error=OSError('disk')))
        with caplog.at_level(logging.ERROR, logger='lock_screen'):
            ls.LockScreen._resume_lockout_state(lock)
        assert lock._fail_count >= ls._FAIL_THRESHOLD
        assert lock._lockout_src is not None
        assert all(not k.sensitive for k in lock._keypad_btns)
        assert 'lockout state unreadable' in caplog.text

    def test_persist_failure_is_logged_and_lockout_holds(self, glib, caplog):
        ls = _ls()
        lock = _lock(_Config(write_error=OSError('read-only')))
        lock._fail_count = ls._FAIL_THRESHOLD - 1
        with caplog.at_level(logging.ERROR, logger='lock_screen'):
            ls.LockScreen._on_pin_result(lock, False, 0, None)
        assert lock._lockout_src is not None
        assert 'lockout state not saved' in caplog.text

    def test_clear_failure_on_unlock_is_logged(self, glib, caplog):
        lock = _lock(_Config(clear_error=OSError('read-only')))
        with caplog.at_level(logging.WARNING, logger='lock_screen'):
            lock._unlock()
        assert lock.unlocked == 1
        assert 'lockout state not cleared' in caplog.text


# ---------------------------------------------------------------- fingerprint

class _FakeVerify:
    """Stands in for fprint_client.Verify: records the run and lets the
    test send its events."""

    runs: list = []

    def __init__(self, conn, on_event, should_retry=None):
        self.conn = conn
        self.on_event = on_event
        self.should_retry = should_retry or (lambda: False)
        self.started = False
        self.cancelled = False
        _FakeVerify.runs.append(self)

    @property
    def active(self):
        return self.started and not self.cancelled

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def miss(self):
        """verify-no-match as the real Verify reports it."""
        self.on_event('no-match', None)
        if not self.should_retry():
            self.on_event('stopped', None)


@pytest.fixture
def fp(monkeypatch):
    import fprint_client
    _FakeVerify.runs = []
    bus = object()
    monkeypatch.setattr(fprint_client, 'system_bus', lambda done: done(bus))
    monkeypatch.setattr(fprint_client, 'Verify', _FakeVerify)
    return _FakeVerify.runs


class TestFingerprintLifecycle:
    def test_wake_while_locked_starts_verify(self, glib, fp):
        lock = _lock()
        _ls().LockScreen.on_blank_changed(lock, False)
        assert len(fp) == 1 and fp[0].started
        assert lock._fp_running is True

    def test_wake_with_lock_hidden_starts_nothing(self, glib, fp):
        lock = _lock()
        lock.visible = False
        _ls().LockScreen.on_blank_changed(lock, False)
        assert fp == []

    def test_probe_done_on_dark_screen_does_not_verify(self, glib, fp):
        lock = _lock(blanked=True)
        _ls().LockScreen._fp_probe_done(lock, 'enrolled')
        assert fp == []
        assert lock._fp_running is False

    def test_try_on_dark_screen_does_not_verify(self, glib, fp):
        lock = _lock(blanked=True)
        _ls().LockScreen.try_fingerprint_unlock(lock)
        assert fp == []

    def test_no_enrolled_finger_starts_nothing(self, glib, fp):
        lock = _lock(fp=False)
        _ls().LockScreen.try_fingerprint_unlock(lock)
        assert fp == []
        _ls().LockScreen._update_fp_hint(lock)
        assert lock._fp_hint.text == ''

    def test_one_run_at_a_time(self, glib, fp):
        lock = _lock()
        _ls().LockScreen.try_fingerprint_unlock(lock)
        _ls().LockScreen.try_fingerprint_unlock(lock)
        assert len(fp) == 1

    def test_no_bus_ends_the_run(self, glib, monkeypatch):
        import fprint_client
        monkeypatch.setattr(fprint_client, 'system_bus',
                            lambda done: done(None))
        lock = _lock()
        _ls().LockScreen.try_fingerprint_unlock(lock)
        assert lock._fp_running is False

    def test_blank_cancels_running_verify(self, glib, fp):
        lock = _lock()
        _ls().LockScreen.try_fingerprint_unlock(lock)
        _ls().LockScreen.on_blank_changed(lock, True)
        assert fp[0].cancelled
        assert lock._fp_running is False

    def test_unlock_cancels_running_verify(self, glib, fp):
        lock = _lock()
        _ls().LockScreen.try_fingerprint_unlock(lock)
        lock._unlock()
        assert fp[0].cancelled
        assert lock._fp_running is False

    def test_lockout_cancels_running_verify(self, glib, fp):
        lock = _lock()
        _ls().LockScreen.try_fingerprint_unlock(lock)
        lock._start_lockout(30)
        assert fp[0].cancelled
        assert lock._fp_running is False
        assert lock._fp_hint.text == ''

    def test_lockout_end_restarts_verify(self, glib, fp, monkeypatch):
        ls = _ls()
        lock = _lock()
        now = [0]
        monkeypatch.setattr(ls.GLib, 'get_monotonic_time', lambda: now[0])
        lock._start_lockout(30)
        assert fp == []
        now[0] = 31 * 1_000_000
        lock._tick_lockout()
        assert lock._lockout_src is None
        assert len(fp) == 1 and fp[0].started

    def test_cancelled_run_result_never_unlocks(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        run = fp[0]
        ls.LockScreen.on_blank_changed(lock, True)
        run.on_event('match', None)
        assert lock.unlocked == 0

    def test_current_run_match_unlocks(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        fp[0].on_event('ready', None)
        assert lock._fp_hint.text == ls.LockScreen.FP_HINT
        fp[0].on_event('match', None)
        assert lock.unlocked == 1
        assert lock.visible is False

    def test_match_on_dark_screen_does_not_unlock(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        lock.app._display_mgr.blanked = True
        fp[0].on_event('match', None)
        assert lock.unlocked == 0

    def test_fingerprint_unlock_mid_typing_clears_buffer(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        lock._pin = '12'
        lock.dots_label.set_text('●●')
        fp[0].on_event('match', None)
        assert lock._pin == ''
        assert lock.dots_label.text == ''

    def test_retry_text_is_shown(self, glib, fp):
        lock = _lock()
        _ls().LockScreen.try_fingerprint_unlock(lock)
        fp[0].on_event('retry', 'Swipe was too short. Try again')
        assert lock._fp_hint.text == 'Swipe was too short. Try again'


class TestFingerprintGate:
    """Off after a restart and after FP_MAX_FAILS misses until the PIN is
    entered; a PIN entry turns it back on."""

    def test_after_restart_needs_the_pin(self, glib, fp):
        import fprint_client
        lock = _lock()
        lock._fp_gate = _gate(pin=False)
        _ls().LockScreen.try_fingerprint_unlock(lock)
        assert fp == []
        assert lock._fp_hint.text == fprint_client.GATE_TEXT['boot']

    def test_misses_keep_verifying_until_the_limit(self, glib, fp):
        import fprint_client
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        run = fp[0]
        for _ in range(fprint_client.FP_MAX_FAILS - 1):
            run.miss()
            assert lock._fp_running is True
            assert lock._fp_hint.text == ls.LockScreen.FP_NO_MATCH
        run.miss()
        assert lock._fp_running is False
        assert lock._fp_gate.fails == fprint_client.FP_MAX_FAILS
        assert lock._fp_hint.text == fprint_client.GATE_TEXT['fails']
        ls.LockScreen.try_fingerprint_unlock(lock)
        assert len(fp) == 1

    def test_pin_turns_it_back_on(self, glib, fp):
        import fprint_client
        ls = _ls()
        lock = _lock()
        lock._fp_gate = _gate(fails=fprint_client.FP_MAX_FAILS)
        ls.LockScreen.try_fingerprint_unlock(lock)
        assert fp == []
        lock._fp_gate.note_pin()
        ls.LockScreen.try_fingerprint_unlock(lock)
        assert len(fp) == 1

    def test_correct_pin_notes_the_gate(self, glib, fp):
        ls = _ls()
        lock = _lock()
        lock._fp_gate = _gate(pin=False)
        ls.LockScreen._on_pin_result(lock, True, 0, None)
        assert lock.unlocked == 1
        assert lock._fp_gate.allowed() == (True, '')

    def test_match_clears_the_misses(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        fp[0].miss()
        assert lock._fp_gate.fails == 1
        fp[0].on_event('match', None)
        assert lock._fp_gate.fails == 0

    def test_no_retry_after_blank(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        run = fp[0]
        ls.LockScreen.on_blank_changed(lock, True)
        assert run.should_retry() is False


class TestFingerprintErrors:
    def test_device_lost_asks_fprintd_again(self, glib, fp):
        ls = _ls()
        lock = _lock()
        asked = []
        lock.refresh_fp_state = lambda: asked.append(1)
        ls.LockScreen._fp_usable = True
        try:
            ls.LockScreen.try_fingerprint_unlock(lock)
            fp[0].on_event('error', 'lost')
            assert lock._fp_running is False
            assert ls.LockScreen._fp_usable is None
            assert asked == [1]
        finally:
            ls.LockScreen._fp_usable = None

    def test_busy_waits_for_the_next_wake(self, glib, fp):
        ls = _ls()
        lock = _lock()
        ls.LockScreen.try_fingerprint_unlock(lock)
        fp[0].on_event('error', 'busy')
        assert lock._fp_running is False
        assert len(fp) == 1
        ls.LockScreen.on_blank_changed(lock, False)
        assert len(fp) == 2


class TestFingerprintProbe:
    @pytest.fixture(autouse=True)
    def _reset(self):
        ls = _ls()
        yield
        ls.LockScreen._fp_usable = None
        ls.LockScreen._fp_probing = False
        ls.LockScreen._fp_probe_misses = 0

    def _probe(self, monkeypatch, states):
        import fprint_client
        calls = []

        def _probe(conn, done):
            calls.append(conn)
            done(states.pop(0))

        monkeypatch.setattr(fprint_client, 'probe', _probe)
        return calls

    def _lock(self):
        ls = _ls()
        lock = _lock()
        del lock._fp_available
        lock.refresh_fp_state = types.MethodType(
            ls.LockScreen.refresh_fp_state, lock)
        return lock

    def test_enrolled_finger_starts_verify(self, glib, fp, monkeypatch):
        ls = _ls()
        self._probe(monkeypatch, ['enrolled'])
        lock = self._lock()
        lock.refresh_fp_state()
        assert ls.LockScreen._fp_usable is True
        assert len(fp) == 1

    def test_none_and_no_device_mean_off(self, glib, fp, monkeypatch):
        ls = _ls()
        self._probe(monkeypatch, ['none', 'no-device'])
        lock = self._lock()
        lock.refresh_fp_state()
        assert ls.LockScreen._fp_usable is False
        lock.refresh_fp_state()
        assert ls.LockScreen._fp_usable is False
        assert fp == []
        assert lock._fp_hint.text == ''

    def test_unknown_keeps_the_last_answer_and_backs_off(
            self, glib, fp, monkeypatch):
        ls = _ls()
        self._probe(monkeypatch, ['enrolled', 'unknown'])
        lock = self._lock()
        lock.refresh_fp_state()
        lock._fp_running = False
        lock.refresh_fp_state()
        assert ls.LockScreen._fp_usable is True
        assert ls.LockScreen._fp_probe_misses == 1
        assert len(glib.timeouts) == 1

    def test_unknown_gives_up_after_the_tries(self, glib, fp, monkeypatch):
        ls = _ls()
        tries = ls.LockScreen._FP_PROBE_TRIES
        self._probe(monkeypatch, ['unknown'] * (tries + 2))
        lock = self._lock()
        for _ in range(tries + 2):
            lock.refresh_fp_state()
        assert len(glib.timeouts) == tries

    def test_available_is_cache_only(self, monkeypatch):
        import fprint_client
        ls = _ls()
        monkeypatch.setattr(fprint_client, 'system_bus', lambda done: (
            pytest.fail('_fp_available must not touch D-Bus')))
        ls.LockScreen._fp_usable = None
        assert ls.LockScreen._fp_available() is False
        ls.LockScreen._fp_usable = True
        assert ls.LockScreen._fp_available() is True


class TestDarkReturnsToGlance:
    def test_blank_folds_the_pin_view(self, glib, fp):
        ls = _ls()
        lock = _lock()
        lock._pin_revealer.on = True
        lock._swipe_hint.visible = False
        lock._pin = '12'
        ls.LockScreen.on_blank_changed(lock, True)
        assert lock._pin_revealer.on is False
        assert lock._swipe_hint.visible is True
        assert lock._pin == ''
        assert lock.glance_shown == 1

    def test_wake_redraws_the_clock_and_arms_the_guard(self, glib, fp,
                                                       monkeypatch):
        ls = _ls()
        lock = _lock()
        monkeypatch.setattr(ls.time, 'time', lambda: 1000.0)
        lock.clock_label.text = 'stale'
        ls.LockScreen.on_blank_changed(lock, False)
        assert lock.clock_label.text != 'stale'
        assert lock._woke_at == 1000.0
        assert ls.LockScreen._touch_only_wakes(lock)
        monkeypatch.setattr(ls.time, 'time', lambda: 1000.5)
        assert not ls.LockScreen._touch_only_wakes(lock)
