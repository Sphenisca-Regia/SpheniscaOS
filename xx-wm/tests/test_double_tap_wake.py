# SPDX-License-Identifier: MPL-2.0
"""Double tap to wake: the config switch, the call rule and the proximity
pocket check (DisplayManager._double_tap_wake, pocket_check.PocketCheck)."""
from types import SimpleNamespace

import pytest


class _SyncGLib:
    SOURCE_REMOVE = False

    @staticmethod
    def idle_add(fn, *a):
        fn(*a)
        return 0

    @staticmethod
    def timeout_add(*_a):
        return 1

    timeout_add_seconds = timeout_add

    @staticmethod
    def source_remove(_tid):
        return None


@pytest.fixture
def dtw(monkeypatch):
    import display_manager
    monkeypatch.setattr(display_manager, 'GLib', _SyncGLib)
    monkeypatch.setattr(display_manager, '_all_event_devices',
                        lambda: ['/dev/input/eventX'])
    monkeypatch.setattr(display_manager, '_watch_evdev', lambda *a, **k: None)
    monkeypatch.setattr(display_manager, '_detect_fp_node', lambda: None)
    wakes = []
    monkeypatch.setattr(display_manager.DisplayManager, '_wake',
                        lambda self: wakes.append(True))

    def make(**kw):
        mgr = display_manager.DisplayManager(**kw)
        monkeypatch.setattr(mgr, 'reset_idle', lambda: None)
        mgr._blanked = True
        return mgr

    def tap(mgr):
        mgr._on_event('/dev/input/event2', display_manager.EV_KEY,
                      display_manager.KEY_WAKEUP, 1)

    return SimpleNamespace(make=make, tap=tap, wakes=wakes)


class _Check:
    """A pocket check whose answer the test gives later."""

    def __init__(self):
        self.pending = []

    def __call__(self, done):
        self.pending.append(done)


class TestDoubleTapWake:
    def test_no_setting_and_no_check_wakes(self, dtw):
        mgr = dtw.make()
        dtw.tap(mgr)
        assert dtw.wakes == [True]

    def test_setting_off_stays_dark(self, dtw):
        check = _Check()
        mgr = dtw.make(get_double_tap_wake=lambda: False, pocket_check=check)
        dtw.tap(mgr)
        assert dtw.wakes == [] and check.pending == []

    def test_broken_setting_reads_as_on(self, dtw):
        def boom():
            raise RuntimeError('config')
        mgr = dtw.make(get_double_tap_wake=boom)
        dtw.tap(mgr)
        assert dtw.wakes == [True]

    def test_live_call_stays_dark(self, dtw):
        check = _Check()
        mgr = dtw.make(pocket_check=check)
        mgr._inhibitors.add('call')
        dtw.tap(mgr)
        assert dtw.wakes == [] and check.pending == []

    @pytest.mark.parametrize('near, woke', [
        (True, []), (False, [True]), (None, [True]),
    ])
    def test_pocket_answer(self, dtw, near, woke):
        check = _Check()
        mgr = dtw.make(get_double_tap_wake=lambda: True, pocket_check=check)
        dtw.tap(mgr)
        assert dtw.wakes == []
        check.pending.pop()(near)
        assert dtw.wakes == woke

    def test_one_reading_at_a_time(self, dtw):
        check = _Check()
        mgr = dtw.make(pocket_check=check)
        dtw.tap(mgr)
        dtw.tap(mgr)
        assert len(check.pending) == 1
        check.pending.pop()(False)
        dtw.tap(mgr)
        assert len(check.pending) == 1

    def test_lit_meanwhile_does_not_wake_again(self, dtw):
        check = _Check()
        mgr = dtw.make(pocket_check=check)
        dtw.tap(mgr)
        mgr._blanked = False  # the power key won the race
        check.pending.pop()(False)
        assert dtw.wakes == []

    def test_check_that_raises_still_wakes(self, dtw):
        def boom(_done):
            raise RuntimeError('bus')
        mgr = dtw.make(pocket_check=boom)
        dtw.tap(mgr)
        assert dtw.wakes == [True] and mgr._pocket_pending is False


# ---- PocketCheck over a fake bus -------------------------------------------

class _Res:
    def __init__(self, value=None, error=None):
        self.value, self.error = value, error


class _FakeConn:
    def __init__(self, props=None, claim_error=False, get_error=False):
        self.props = props
        self.claim_error = claim_error
        self.get_error = get_error
        self.calls = []

    def call(self, bus, path, iface, method, args, reply, flags, timeout,
             cancellable, callback):
        self.calls.append(method)
        if callback is None:
            return
        if method == 'ClaimProximity':
            res = _Res(error=self.claim_error)
        elif method == 'GetAll':
            res = _Res(value=(self.props,), error=self.get_error)
        else:
            res = _Res()
        callback(self, res)

    def call_finish(self, res):
        if res.error:
            from gi.repository import GLib
            raise GLib.Error('fake')
        return SimpleNamespace(unpack=lambda: res.value)


@pytest.fixture
def run_check(monkeypatch):
    # Imported here, not at module level: a test module collected earlier
    # may leave a stub gi installed until the session starts (conftest).
    from gi.repository import GLib

    import pocket_check
    timers = []
    fake_glib = SimpleNamespace(
        Error=GLib.Error, Variant=GLib.Variant, VariantType=GLib.VariantType,
        SOURCE_REMOVE=False,
        timeout_add=lambda ms, fn: timers.append(ms) or fn())
    monkeypatch.setattr(pocket_check, 'GLib', fake_glib)

    def run(conn):
        answers = []
        check = pocket_check.PocketCheck(get_bus=lambda done: done(conn))
        check(answers.append)
        return answers, timers

    return run


class TestPocketCheck:
    def test_covered(self, run_check):
        conn = _FakeConn({'HasProximity': True, 'ProximityNear': True})
        answers, timers = run_check(conn)
        assert answers == [True]
        assert conn.calls == ['ClaimProximity', 'GetAll', 'ReleaseProximity']
        assert timers == [200]

    def test_clear(self, run_check):
        conn = _FakeConn({'HasProximity': True, 'ProximityNear': False})
        answers, _ = run_check(conn)
        assert answers == [False]
        assert conn.calls[-1] == 'ReleaseProximity'

    def test_no_sensor(self, run_check):
        conn = _FakeConn({'HasProximity': False, 'ProximityNear': False})
        answers, _ = run_check(conn)
        assert answers == [None]
        assert conn.calls[-1] == 'ReleaseProximity'

    def test_no_service(self, run_check):
        conn = _FakeConn(claim_error=True)
        answers, _ = run_check(conn)
        assert answers == [None]
        # Nothing was claimed, so nothing is released.
        assert conn.calls == ['ClaimProximity']

    def test_read_error_still_releases(self, run_check):
        conn = _FakeConn(get_error=True)
        answers, _ = run_check(conn)
        assert answers == [None]
        assert conn.calls == ['ClaimProximity', 'GetAll', 'ReleaseProximity']

    def test_no_bus(self, run_check):
        answers, _ = run_check(None)
        assert answers == [None]


class TestConfig:
    def test_default_on_and_corrupt_reads_on(self):
        import config
        cfg = config.ShellConfig.__new__(config.ShellConfig)
        cfg.data = {}
        assert cfg.double_tap_wake is True
        cfg.data = {'double_tap_wake': 'no'}
        assert cfg.double_tap_wake is True
        cfg.data = {'double_tap_wake': False}
        assert cfg.double_tap_wake is False
        assert config.DEFAULT_CONFIG['double_tap_wake'] is True

    def test_backup_exports_validates_and_restores(self, tmp_path,
                                                   monkeypatch):
        import backup
        import config
        monkeypatch.setenv('HOME', str(tmp_path / 'home'))
        cfg = config.ShellConfig()
        cfg.data.pop('double_tap_wake', None)
        payload = backup.export_backup(cfg)
        # Never set: exported as the default, on.
        assert payload['double_tap_wake'] is True
        assert backup.validate_backup(payload)[0] is True
        bad = dict(payload, double_tap_wake='yes')
        ok, err = backup.validate_backup(bad)
        assert not ok and 'double_tap_wake' in err
        monkeypatch.setattr(cfg, 'save', lambda: None)
        monkeypatch.setattr(cfg, 'set_home_slots', lambda _slots: None)
        payload.pop('gestures', None)  # no gestures.json write
        assert backup.restore_backup(cfg, dict(payload, double_tap_wake=False))
        assert cfg.double_tap_wake is False
