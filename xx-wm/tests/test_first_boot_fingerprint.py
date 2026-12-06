# SPDX-License-Identifier: MPL-2.0
"""First boot's optional fingerprint step: offered only after a PIN, only
with a sensor that has nothing enrolled; enrols one finger; Skip cancels."""
from types import SimpleNamespace

import pytest

import first_boot_fingerprint as fbf
import fprint_client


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
def fp(monkeypatch):
    state = {'probe': 'none', 'bus': object(), 'shown': [], 'actions': [],
             'left': 0}
    monkeypatch.setattr(fprint_client, 'system_bus',
                        lambda done: done(state['bus']))
    monkeypatch.setattr(fprint_client, 'probe',
                        lambda conn, done: done(state['probe']))
    _FakeEnroll.made = []
    monkeypatch.setattr(fprint_client, 'Enroll', _FakeEnroll)

    def make():
        step = fbf.FingerprintStep()

        def leave():
            state['left'] += 1

        step.bind(state['shown'].append,
                  lambda label, sensitive: state['actions'].append(
                      (label, sensitive)),
                  leave)
        step.prefetch()
        return step

    state['make'] = make
    return state


class TestOffer:
    @pytest.mark.parametrize('probe, offered', [
        ('none', True), ('enrolled', False), ('no-device', False),
        ('unknown', False)])
    def test_only_an_empty_sensor(self, fp, probe, offered):
        fp['probe'] = probe
        assert fp['make']().offered is offered

    def test_no_bus(self, fp):
        fp['bus'] = None
        assert fp['make']().offered is False

    def test_conftest_default_has_no_sensor(self):
        step = fbf.FingerprintStep()
        step.prefetch()
        assert step.offered is False


class TestEnrol:
    def test_enter_resets(self, fp):
        step = fp['make']()
        step.enter()
        assert fp['shown'][-1] == fbf.INTRO
        assert fp['actions'][-1] == ('Add fingerprint', True)

    def test_success_then_next(self, fp):
        step = fp['make']()
        step.on_action()
        op = _FakeEnroll.made[-1]
        assert op.started and op.finger == fprint_client.FINGERS[0]
        assert fp['actions'][-1] == ('Adding…', False)
        step.on_action()  # a second tap while enrolling does nothing
        assert len(_FakeEnroll.made) == 1
        op.on_event('ready', 8)
        assert fp['shown'][-1].startswith('0 of 8')
        op.on_event('stage', (4, 8))
        assert fp['shown'][-1].startswith('4 of 8 · Now the edges')
        op.on_event('retry', 'Lift your finger, then try again')
        assert fp['shown'][-1] == 'Lift your finger, then try again'
        op.on_event('done', (True, 'enroll-completed'))
        assert fp['shown'][-1] == fbf.ADDED
        assert fp['actions'][-1] == ('Next', True)
        assert fp['left'] == 0
        step.on_action()
        assert fp['left'] == 1

    def test_failure_offers_a_retry(self, fp):
        step = fp['make']()
        step.on_action()
        _FakeEnroll.made[-1].on_event('done', (False, 'enroll-duplicate'))
        assert fp['shown'][-1] == 'That fingerprint is already added'
        assert fp['actions'][-1] == ('Try again', True)
        step.on_action()
        assert len(_FakeEnroll.made) == 2

    def test_error_offers_a_retry(self, fp):
        step = fp['make']()
        step.on_action()
        _FakeEnroll.made[-1].on_event('error', 'busy')
        assert 'busy' in fp['shown'][-1]
        assert fp['actions'][-1] == ('Try again', True)

    def test_skip_cancels_and_ignores_late_events(self, fp):
        step = fp['make']()
        step.on_action()
        op = _FakeEnroll.made[-1]
        shown = len(fp['shown'])
        step.on_skip()
        assert op.cancelled and fp['left'] == 1
        op.on_event('error', 'cancelled')
        assert len(fp['shown']) == shown

    def test_no_bus_never_enrols(self, fp):
        fp['bus'] = None
        step = fp['make']()
        step.on_action()
        assert _FakeEnroll.made == []


class TestWizard:
    def _wizard(self, step):
        stack = SimpleNamespace(name=None)
        stack.set_visible_child_name = lambda n: setattr(stack, 'name', n)
        return SimpleNamespace(
            _fp_step=step, _stack=stack, _confirm_buf='123456',
            _pin_entered='123456', _config=SimpleNamespace(),
            _confirm_dots=None, _pin_error=None)

    def _confirm(self, wizard, monkeypatch):
        import first_boot
        stored = []
        monkeypatch.setattr(first_boot, '_store_pin',
                            lambda config, pin: stored.append(pin))
        wizard._after_pin_step = (
            lambda: first_boot.FirstBootWizard._after_pin_step(wizard))
        first_boot.FirstBootWizard._on_pin_confirm(wizard, None)
        assert stored == ['123456']
        return wizard._stack.name

    def test_offered_goes_to_the_step(self, fp, monkeypatch):
        step = fp['make']()
        assert self._confirm(self._wizard(step), monkeypatch) == 'fingerprint'
        assert fp['shown'][-1] == fbf.INTRO

    def test_not_offered_goes_to_theme(self, fp, monkeypatch):
        fp['probe'] = 'no-device'
        step = fp['make']()
        assert self._confirm(self._wizard(step), monkeypatch) == 'theme'

    def test_tour_only_has_no_step(self, monkeypatch):
        assert self._confirm(self._wizard(None), monkeypatch) == 'theme'

    def test_skip_without_a_pin_never_reaches_the_step(self):
        # The PIN step's Skip goes straight to the theme: no fingerprint
        # without a PIN to fall back to.
        import inspect

        import first_boot
        src = inspect.getsource(first_boot.FirstBootWizard._build_pin_step)
        assert "set_visible_child_name('theme')" in src
