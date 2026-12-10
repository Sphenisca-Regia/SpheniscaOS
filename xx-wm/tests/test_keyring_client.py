# SPDX-License-Identifier: MPL-2.0
"""keyring_client: the shell hands PINs to xx-keyring at the right moments.

A fake ``xx-keyring`` (a script under tmp_path) records each call's argv
and stdin and exits with the code a test asks for. The PINs here are test
values; the point is that they travel on stdin and never in argv."""
import json
import sys
import time
from types import SimpleNamespace

import pytest

import keyring_client as kc

PIN = '482913'
NEW = '771204'

FAKE = '''#!%s -I
import json, os, sys, time
cmd = sys.argv[1] if len(sys.argv) > 1 else ''
data = sys.stdin.read()
with open(os.environ['FAKE_KEYRING_LOG'], 'a') as log:
    log.write(json.dumps({'argv': sys.argv[1:], 'stdin': data}) + '\\n')
time.sleep(float(os.environ.get('FAKE_KEYRING_SLEEP_' + cmd, '0')))
sys.stdout.write(os.environ.get('FAKE_KEYRING_OUT_' + cmd, ''))
sys.exit(int(os.environ.get('FAKE_KEYRING_EXIT_' + cmd, '0')))
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    helper = tmp_path / 'xx-keyring'
    helper.write_text(FAKE % sys.executable)
    helper.chmod(0o755)
    log = tmp_path / 'calls.jsonl'
    monkeypatch.setenv('XX_WM_KEYRING', '1')
    monkeypatch.setenv('XX_WM_KEYRING_HELPER', str(helper))
    monkeypatch.setenv('FAKE_KEYRING_LOG', str(log))
    for cmd in ('unlock', 'add', 'drop', 'reset'):
        for knob in ('EXIT', 'SLEEP', 'OUT'):
            monkeypatch.delenv('FAKE_KEYRING_%s_%s' % (knob, cmd),
                               raising=False)
    kc._reset_for_tests()
    # No bus watch in tests: the callbacks are driven directly.
    kc._state['watch'] = 0

    def calls():
        if not log.exists():
            return []
        out = [json.loads(line) for line in log.read_text().splitlines()]
        for call in out:
            for arg in call['argv']:
                assert PIN not in arg and NEW not in arg
        return out

    yield SimpleNamespace(path=str(helper), calls=calls,
                          exit=lambda cmd, code: monkeypatch.setenv(
                              'FAKE_KEYRING_EXIT_' + cmd, str(code)),
                          sleep=lambda cmd, secs: monkeypatch.setenv(
                              'FAKE_KEYRING_SLEEP_' + cmd, str(secs)),
                          out=lambda cmd, text: monkeypatch.setenv(
                              'FAKE_KEYRING_OUT_' + cmd, text))
    kc._reset_for_tests()


def _wait(predicate, timeout=20.0):
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, 'timed out waiting'
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.01)


def _verdict(current, new, pin_held=True):
    """prepare_change's (may_change, why, retry_after) and whether it came
    back at once."""
    ready = []
    kc.prepare_change(current, new, lambda *a: ready.append(a),
                      pin_held=pin_held)
    at_once = bool(ready)
    _wait(lambda: ready)
    assert len(ready) == 1
    return ready[0], at_once


def _prepare(current, new):
    """prepare_change's may_change and whether it came back at once."""
    verdict, at_once = _verdict(current, new)
    return verdict[0], at_once


def _settings(call, *args):
    """A settings_lock call's final verdict: the return, or on_async's."""
    later = []
    ok, message = call(*args, lambda *a: later.append(a))
    if ok is not None:
        assert later == []
        return ok, message
    _wait(lambda: later)
    assert len(later) == 1
    return later[0]


def _note(pin):
    codes = []
    started = kc.note_unlock(pin, codes.append)
    if started:
        _wait(lambda: codes)
    return started, codes


class TestSwitch:
    def test_off_outside_the_session(self):
        assert kc.enabled({}) is False
        assert kc.enabled({'XX_WM_SESSION': '1'}) is True
        assert kc.enabled({'XX_WM_SESSION': '1', 'XX_WM_KEYRING': '0'}) \
            is False
        assert kc.enabled({'XX_WM_KEYRING': '1'}) is True

    def test_helper_must_be_executable(self, tmp_path):
        script = tmp_path / 'xx-keyring'
        script.write_text('#!/bin/sh\n')
        env = {'XX_WM_KEYRING_HELPER': str(script)}
        assert kc.helper_path(env) is None
        script.chmod(0o755)
        assert kc.helper_path(env) == str(script)

    def test_disabled_does_nothing(self, fake, monkeypatch):
        monkeypatch.setenv('XX_WM_KEYRING', '0')
        assert kc.note_unlock(PIN) is False
        assert _prepare(PIN, NEW) == (True, True)
        done = []
        kc.settle(PIN, NEW, True, done.append)
        assert done == [None]
        assert fake.calls() == []

    def test_missing_helper_never_blocks_a_change(self, fake, monkeypatch,
                                                  tmp_path):
        monkeypatch.setenv('XX_WM_KEYRING_HELPER', str(tmp_path / 'none'))
        monkeypatch.setattr(kc, 'HELPER_PATHS', ())
        assert _prepare(PIN, NEW) == (True, True)
        assert kc.note_unlock(PIN) is False


class TestUnlock:
    def test_first_unlock_opens_with_pin_on_stdin(self, fake):
        started, codes = _note(PIN)
        assert started and codes == [0]
        assert fake.calls() == [{'argv': ['unlock'], 'stdin': PIN + '\n'}]
        assert kc._state['opened'] is True

    def test_later_unlocks_skip_the_helper(self, fake):
        _note(PIN)
        assert kc.note_unlock(PIN) is False
        assert len(fake.calls()) == 1

    def test_no_pin_opens_with_an_empty_line(self, fake):
        started, codes = _note('')
        assert started and codes == [0]
        assert fake.calls() == [{'argv': ['unlock'], 'stdin': '\n'}]

    def test_one_run_at_a_time(self, fake):
        fake.sleep('unlock', 0.5)
        codes = []
        assert kc.note_unlock(PIN, codes.append) is True
        assert kc.note_unlock(PIN) is False
        _wait(lambda: codes)
        assert len(fake.calls()) == 1

    def test_daemon_down_retries_at_the_next_unlock(self, fake):
        fake.exit('unlock', kc.EXIT_DAEMON)
        _started, codes = _note(PIN)
        assert codes == [kc.EXIT_DAEMON]
        assert kc._state['opened'] is False
        fake.exit('unlock', 0)
        _started, codes = _note(PIN)
        assert codes == [0]
        assert len(fake.calls()) == 2

    @pytest.mark.parametrize('code', [kc.EXIT_STALE, kc.EXIT_FOREIGN,
                                      kc.EXIT_WRONG_PIN, kc.EXIT_RESET])
    def test_a_wrap_out_of_step_stops_retrying(self, fake, code):
        # A PIN the helper refuses (6) would count toward its lockout at
        # every retry: never retried either.
        fake.exit('unlock', code)
        _started, codes = _note(PIN)
        assert codes == [code]
        assert kc.note_unlock(PIN) is False
        assert len(fake.calls()) == 1

    @pytest.mark.parametrize('code', [kc.EXIT_LOCKED_OUT, kc.EXIT_HELPER,
                                      kc.EXIT_IO])
    def test_passing_trouble_retries_at_the_next_unlock(self, fake, code):
        fake.exit('unlock', code)
        _started, codes = _note(PIN)
        assert codes == [code]
        assert kc._state['opened'] is False
        assert kc.needs_reset() is False
        fake.exit('unlock', 0)
        assert _note(PIN)[1] == [0]

    def test_a_reset_is_remembered_for_settings(self, fake):
        assert kc.needs_reset() is False
        fake.exit('unlock', kc.EXIT_RESET)
        _note(PIN)
        assert kc.needs_reset() is True

    def test_daemon_restart_reopens(self, fake):
        kc._on_vanished(None, kc.SECRET_SERVICE)  # not up yet: no effect
        kc._on_appeared(None, kc.SECRET_SERVICE, ':1.5')
        _note(PIN)
        assert kc._state['opened'] is True
        kc._on_vanished(None, kc.SECRET_SERVICE)  # crashed
        assert kc._state['opened'] is False
        started, codes = _note(PIN)
        assert started and codes == [0]
        assert len(fake.calls()) == 2

    def test_first_vanished_answer_keeps_it_open(self, fake):
        _note(PIN)
        kc._on_vanished(None, kc.SECRET_SERVICE)
        assert kc._state['opened'] is True


class TestChange:
    def test_prepare_adds_then_settle_unlocks_the_new_pin(self, fake):
        assert _prepare(PIN, NEW) == (True, False)
        done = []
        kc.settle(PIN, NEW, True, done.append)
        _wait(lambda: done)
        assert fake.calls() == [
            {'argv': ['add'], 'stdin': PIN + '\n' + NEW + '\n'},
            {'argv': ['unlock'], 'stdin': NEW + '\n'},
        ]
        assert kc._state['opened'] is True

    def test_failed_change_drops_the_new_pin(self, fake):
        assert _prepare(PIN, NEW) == (True, False)
        done = []
        kc.settle(PIN, NEW, False, done.append)
        _wait(lambda: done)
        assert [c['argv'] for c in fake.calls()] == [['add'], ['drop']]
        assert fake.calls()[1]['stdin'] == PIN + '\n' + NEW + '\n'

    def test_io_error_refuses_a_change_from_a_pin(self, fake):
        fake.exit('add', kc.EXIT_IO)
        assert _prepare(PIN, NEW) == (False, False)

    def test_the_first_pin_needs_no_add(self, fake):
        fake.exit('add', kc.EXIT_IO)
        assert _prepare('', NEW) == (True, True)
        done = []
        kc.settle('', NEW, True, done.append)
        _wait(lambda: done)
        assert fake.calls() == [{'argv': ['unlock'], 'stdin': NEW + '\n'}]

    def test_a_failed_first_pin_leaves_the_keyring_alone(self, fake):
        assert _prepare('', NEW) == (True, True)
        done = []
        kc.settle('', NEW, False, done.append)
        assert done == [None]
        assert fake.calls() == []

    @pytest.mark.parametrize('code', [kc.EXIT_STALE, kc.EXIT_FOREIGN,
                                      kc.EXIT_RESET])
    def test_a_wrap_out_of_step_never_refuses(self, fake, code):
        fake.exit('add', code)
        assert _prepare(PIN, NEW) == (True, False)

    def test_a_wrong_current_pin_refuses(self, fake):
        fake.exit('add', kc.EXIT_WRONG_PIN)
        assert _verdict(PIN, NEW) == ((False, kc.WRONG_PIN, 0), False)

    def test_a_lockout_refuses_with_the_seconds(self, fake):
        fake.exit('add', kc.EXIT_LOCKED_OUT)
        fake.out('add', '90\n')
        assert _verdict(PIN, NEW) == ((False, kc.LOCKED_OUT, 90), False)

    def test_an_unreachable_helper_refuses_only_a_pin_it_holds(self, fake):
        fake.exit('add', kc.EXIT_HELPER)
        assert _verdict(PIN, NEW) == ((False, kc.REFUSED, 0), False)
        assert _verdict(PIN, NEW, pin_held=False) == ((True, None, 0), False)

    def test_timeout_refuses(self, fake, monkeypatch):
        monkeypatch.setattr(kc, 'PREPARE_TIMEOUT_S', 0.5)
        fake.sleep('add', 10)
        began = time.monotonic()
        assert _prepare(PIN, NEW) == (False, False)
        assert time.monotonic() - began < 5

    def test_prepare_never_waits_on_the_helper(self, fake):
        fake.sleep('add', 1)
        ready = []
        began = time.monotonic()
        kc.prepare_change(PIN, NEW, lambda *a: ready.append(a))
        assert time.monotonic() - began < 0.5
        assert ready == []
        _wait(lambda: ready)
        assert ready == [(True, None, 0)]


class FakeConfig:
    def __init__(self, pin=None, in_helper=False):
        self.pin = pin
        self.pin_in_helper = in_helper
        self.cleared = 0

    @property
    def pin_hash(self):
        if self.pin is None:
            return None
        return 'helper$' if self.pin_in_helper else 'hash'

    def verify_pin(self, pin):
        return pin == self.pin

    def set_pin(self, pin):
        self.pin = pin

    def clear_pin(self):
        self.pin = None
        self.cleared += 1

    def get_lockout_state(self):
        return 0, 0

    def get_lockout_start(self):
        return 0

    def clear_lockout_state(self):
        pass


class TestPinChangeHook:
    def test_local_change_is_bracketed(self, fake):
        import helper_client
        cfg = FakeConfig(PIN)
        results = []
        helper_client.pin_change(cfg, PIN, NEW,
                                 lambda *a: results.append(a))
        assert results == []  # the wrap learns the new PIN first
        _wait(lambda: results)
        assert results == [(True, 0, None)]
        assert cfg.pin == NEW
        _wait(lambda: len(fake.calls()) == 2)
        assert [c['argv'] for c in fake.calls()] == [['add'], ['unlock']]

    def test_refusal_keeps_the_old_pin(self, fake):
        import helper_client
        fake.exit('add', kc.EXIT_IO)
        cfg = FakeConfig(PIN)
        results = []
        helper_client.pin_change(cfg, PIN, NEW,
                                 lambda *a: results.append(a))
        _wait(lambda: results)
        assert results == [(False, 0, kc.REFUSED)]
        assert cfg.pin == PIN
        assert [c['argv'] for c in fake.calls()] == [['add']]

    def test_helper_refuses_set_pin_so_the_new_pin_is_dropped(
            self, fake, monkeypatch):
        import helper_client
        order = []
        monkeypatch.setattr(
            helper_client, 'set_pin',
            lambda cur, new, reply: (order.append('SetPin'),
                                     reply(True, (False, 30))))
        cfg = FakeConfig(PIN, in_helper=True)
        results = []
        helper_client.pin_change(cfg, PIN, NEW,
                                 lambda *a: results.append(a))
        _wait(lambda: results)
        assert results == [(False, 30, None)]
        _wait(lambda: len(fake.calls()) == 2)
        assert [c['argv'] for c in fake.calls()] == [['add'], ['drop']]
        assert order == ['SetPin']

    def test_settings_reports_the_refusal(self, fake):
        import settings_lock
        fake.exit('add', kc.EXIT_IO)
        cfg = FakeConfig(PIN)
        ok, message = _settings(settings_lock.change_pin, cfg, PIN, NEW, NEW)
        assert ok is False
        assert message == settings_lock.KEYRING_REFUSED
        assert cfg.pin == PIN

    def test_settings_helper_path_reports_the_refusal(self, fake):
        import settings_lock
        fake.exit('add', kc.EXIT_IO)
        cfg = FakeConfig(PIN, in_helper=True)
        assert _settings(settings_lock.change_pin, cfg, PIN, NEW, NEW) == (
            False, settings_lock.KEYRING_REFUSED)

    @pytest.mark.parametrize('code,out,message', [
        (kc.EXIT_WRONG_PIN, '', 'Current PIN is wrong.'),
        (kc.EXIT_LOCKED_OUT, '60\n', 'Locked out — try again in 60s.')])
    def test_helper_refusal_answers_before_set_pin(self, fake, monkeypatch,
                                                   code, out, message):
        # xx-keyring add asked the helper first (KeyringKeyPair, counted):
        # SetPin is not asked, so the miss counts once.
        import helper_client
        import settings_lock
        monkeypatch.setattr(helper_client, 'set_pin',
                            lambda *_a: pytest.fail('SetPin asked'))
        fake.exit('add', code)
        fake.out('add', out)
        cfg = FakeConfig(PIN, in_helper=True)
        assert _settings(settings_lock.change_pin, cfg, PIN, NEW, NEW) == (
            False, message)
        assert [c['argv'] for c in fake.calls()] == [['add']]

    def test_settings_local_change_answers_later(self, fake):
        import settings_lock
        cfg = FakeConfig(PIN)
        later = []
        ok, _message = settings_lock.change_pin(
            cfg, PIN, NEW, NEW, lambda *a: later.append(a))
        assert ok is None
        _wait(lambda: later)
        assert later == [(True, 'PIN changed.')]
        assert cfg.pin == NEW

    def test_the_first_pin_answers_at_once(self, fake):
        import helper_client
        cfg = FakeConfig(None)
        results = []
        helper_client.pin_change(cfg, '', NEW, lambda *a: results.append(a))
        assert results == [(True, 0, None)]
        assert cfg.pin == NEW
        _wait(lambda: len(fake.calls()) == 1)
        assert fake.calls() == [{'argv': ['unlock'], 'stdin': NEW + '\n'}]


class TestRemovePinHook:
    def test_local_remove_keeps_the_empty_pin(self, fake):
        import settings_lock
        cfg = FakeConfig(PIN)
        assert _settings(settings_lock.remove_pin, cfg, PIN) == (
            True, 'PIN removed.')
        assert cfg.pin is None
        _wait(lambda: len(fake.calls()) == 2)
        calls = fake.calls()
        assert calls[0] == {'argv': ['add'], 'stdin': PIN + '\n\n'}
        assert calls[1] == {'argv': ['unlock'], 'stdin': '\n'}

    def test_wrong_pin_never_reaches_the_keyring(self, fake):
        import settings_lock
        cfg = FakeConfig(PIN)
        ok, _message = settings_lock.remove_pin(cfg, NEW)
        assert ok is False
        assert cfg.pin == PIN
        assert fake.calls() == []

    def test_local_refusal_keeps_the_pin(self, fake):
        import settings_lock
        fake.exit('add', kc.EXIT_IO)
        cfg = FakeConfig(PIN)
        assert _settings(settings_lock.remove_pin, cfg, PIN) == (
            False, settings_lock.KEYRING_REFUSED)
        assert cfg.pin == PIN

    @pytest.mark.parametrize('done,last', [(True, 'unlock'),
                                           (False, 'drop')])
    def test_helper_remove_settles_by_the_outcome(self, fake, monkeypatch,
                                                  done, last):
        import helper_client
        import settings_lock
        monkeypatch.setattr(helper_client, 'clear_pin',
                            lambda cur, reply: reply(True, (done, 0)))
        cfg = FakeConfig(PIN, in_helper=True)
        ok, _message = _settings(settings_lock.remove_pin, cfg, PIN)
        assert ok is done
        _wait(lambda: len(fake.calls()) == 2)
        assert [c['argv'] for c in fake.calls()] == [['add'], [last]]


class TestReset:
    def test_reset_moves_the_old_keyring_aside(self, fake):
        import settings_lock
        fake.exit('unlock', kc.EXIT_RESET)
        _note(PIN)
        assert settings_lock.keyring_needs_reset() is True
        later = []
        assert settings_lock.reset_keyring(
            PIN, lambda *a: later.append(a)) is None
        _wait(lambda: later)
        assert later == [(True, settings_lock.KEYRING_RESET_DONE)]
        assert fake.calls()[-1] == {'argv': ['reset'], 'stdin': PIN + '\n'}
        assert kc.needs_reset() is False

    @pytest.mark.parametrize('code,out,ok,message', [
        (kc.EXIT_WRONG_PIN, '', False, 'Current PIN is wrong.'),
        (kc.EXIT_LOCKED_OUT, '30\n', False,
         'Locked out — try again in 30s.'),
        (kc.EXIT_HELPER, '', False, 'Could not reach the PIN service.'),
        (kc.EXIT_IO, '', False, 'Could not start a fresh keyring.'),
        (kc.EXIT_NOT_RESET, '', True,
         'Saved passwords open again; nothing to reset.')])
    def test_reset_verdicts(self, fake, code, out, ok, message):
        import settings_lock
        kc._state['reset'] = True
        fake.exit('reset', code)
        fake.out('reset', out)
        later = []
        settings_lock.reset_keyring(PIN, lambda *a: later.append(a))
        _wait(lambda: later)
        assert later == [(ok, message)]
        assert kc.needs_reset() is (not ok)

    def test_no_helper_says_so_at_once(self, fake, monkeypatch):
        import settings_lock
        monkeypatch.setenv('XX_WM_KEYRING', '0')
        assert settings_lock.reset_keyring(PIN, lambda *a: None) == (
            'Saved passwords are not available here.')


class TestUserText:
    def test_pin_once_and_fingerprint_are_said(self):
        import settings_fingerprint
        import settings_lock
        assert 'once after each restart' in settings_lock.KEYRING_ONCE_NOTE
        assert 'Fingerprint does not open' in settings_lock.KEYRING_ONCE_NOTE
        rows = settings_fingerprint.plan_rows('ready', ['right-thumb'], True,
                                              False)
        assert ('add', settings_fingerprint.ADD_SUBTITLE) in rows
        assert 'saved passwords' in settings_fingerprint.ADD_SUBTITLE
        assert "can't be opened" in settings_lock.KEYRING_RESET_NOTE

    def test_a_reinstall_losing_them_is_said(self):
        import settings_lock
        note = settings_lock.KEYRING_DEVICE_NOTE
        # Owner, 2026-12-09: it starts with "Saved passwords".
        assert note == ('Saved passwords are tied to this phone: '
                        'reinstalling the system erases them.')
        # One short sentence, after the PIN-once note in the same row.
        assert note.count('.') == 1 and note.endswith('.')
        assert settings_lock.KEYRING_NOTE == (
            settings_lock.KEYRING_ONCE_NOTE + ' ' + note)

    def test_the_note_names_saved_passwords_without_starting_twice(self):
        import settings_lock
        sentences = [s.strip() for s in settings_lock.KEYRING_NOTE.split('.')
                     if s.strip()]
        assert sentences == [
            'Your PIN opens saved passwords once after each restart',
            'Fingerprint does not open them',
            'Saved passwords are tied to this phone: reinstalling the '
            'system erases them',
        ]
        # Only the last sentence starts with the row's subject.
        assert [s for s in sentences if s.startswith('Saved passwords')] == [
            sentences[-1]]

    def test_screen_lock_shows_it_with_the_pin_rows(self, monkeypatch):
        import settings_lock
        ui = settings_lock.ui
        rows = []

        def nav_row(title, subtitle='', on_activate=None):
            row = SimpleNamespace(title=title, set_visible=lambda _v: None)
            rows.append(('nav', title))
            return row

        def note_row(text):
            rows.append(('note', text))
            return SimpleNamespace(text=text)

        monkeypatch.setattr(ui, 'nav_row', nav_row)
        monkeypatch.setattr(ui, 'note_row', note_row)
        monkeypatch.setattr(ui, 'set_subtitle', lambda _row, _text: None)
        monkeypatch.setattr(ui, 'group',
                            lambda title, items=(), note=None:
                            ['cap', list(items), SimpleNamespace()])
        win = SimpleNamespace(config=SimpleNamespace(pin_hash='set'))
        settings_lock.LockSection().build(win)
        assert ('note', settings_lock.KEYRING_NOTE) in rows
        assert ('nav', 'Change PIN') in rows
        assert rows.index(('nav', 'Change PIN')) < rows.index(
            ('note', settings_lock.KEYRING_NOTE))


class TestLockScreenHook:
    def _lock(self, pin_hash):
        unlocked = []
        return SimpleNamespace(
            _pin=PIN, _config=SimpleNamespace(pin_hash=pin_hash),
            _fp_gate=SimpleNamespace(note_pin=lambda: None),
            _unlock=lambda: unlocked.append(1), unlocked=unlocked)

    def test_matched_pin_goes_to_the_keyring_before_the_wipe(
            self, fake, monkeypatch):
        import lock_screen
        import smart_lock
        monkeypatch.setattr(smart_lock, 'note_pin_unlock', lambda _c: None)
        lock = self._lock('hash')
        lock_screen.LockScreen._on_pin_result(lock, True, 0, None)
        assert lock.unlocked == [1]
        _wait(lambda: kc._state['opened'])
        assert fake.calls() == [{'argv': ['unlock'], 'stdin': PIN + '\n'}]

    def test_no_pin_unlock_opens_with_an_empty_pin(self, fake, monkeypatch):
        import lock_screen
        seen = []
        monkeypatch.setattr(kc, 'note_unlock',
                            lambda pin, on_done=None: seen.append(pin))
        for name in ('_stop_fingerprint', '_stop_clock_tick',
                     '_stop_glance_timer'):
            monkeypatch.setattr(lock_screen.LockScreen, name,
                                lambda _self: None)
        lock = SimpleNamespace(
            _config=FakeConfig(None), _fail_count=3, _lockout_src=None,
            _pin='', _open_shade_after_unlock=False,
            _on_unlock=lambda: None, set_visible=lambda _v: None,
            _refresh_dots=lambda: None)
        lock_screen.LockScreen._unlock(lock)
        assert seen == ['']
        seen.clear()
        lock._config = FakeConfig(PIN)
        lock_screen.LockScreen._unlock(lock)
        assert seen == []
