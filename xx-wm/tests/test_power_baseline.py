# SPDX-License-Identifier: MPL-2.0
"""tools/power_baseline.py against a fake sysfs tree."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    'power_baseline', REPO / 'tools' / 'power_baseline.py')
assert _SPEC is not None and _SPEC.loader is not None
pb = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pb)


def _write(path: Path, **files) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for name, value in files.items():
        (path / name).write_text(f'{value}\n')
    return path


class Phone:
    """A sysfs root with a battery, a USB supply, a panel and radios."""

    def __init__(self, root: Path) -> None:
        self.root = root
        supplies = root / 'class' / 'power_supply'
        self.battery = _write(
            supplies / 'battery', type='Battery', status='Discharging',
            current_now=-150000, voltage_now=3900000, capacity=64,
            charge_full=4200000, charge_full_design=4800000, cycle_count=212)
        self.usb = _write(supplies / 'usb', type='USB', online=0)
        self.panel = _write(root / 'class' / 'drm' / 'card0-DSI-1',
                            status='connected', dpms='Off')
        _write(root / 'class' / 'drm' / 'card0-DP-1',
               status='disconnected', dpms='On')
        self.light = _write(root / 'class' / 'backlight' / 'panel',
                            brightness=0)
        _write(root / 'class' / 'rfkill' / 'rfkill0', type='wlan',
               soft=0, hard=0)
        _write(root / 'class' / 'rfkill' / 'rfkill1', type='wwan',
               soft=1, hard=0)

    def currents(self, *values_ua: int):
        """A sleep() that steps current_now through ``values_ua``."""
        queue = list(values_ua)
        (self.battery / 'current_now').write_text(f'{queue.pop(0)}\n')

        def sleep(_seconds: float) -> None:
            if queue:
                (self.battery / 'current_now').write_text(
                    f'{queue.pop(0)}\n')
        return sleep


@pytest.fixture
def phone(tmp_path: Path) -> Phone:
    return Phone(tmp_path / 'sys')


class TestReadings:
    def test_discharge_is_positive_whatever_the_driver_sign(self, phone):
        assert pb.battery_ma(phone.battery) == 150.0
        (phone.battery / 'current_now').write_text('150000\n')
        assert pb.battery_ma(phone.battery) == 150.0

    def test_charging_is_negative(self, phone):
        (phone.battery / 'status').write_text('Charging\n')
        assert pb.battery_ma(phone.battery) == -150.0

    def test_power_only_gauge_divides_by_the_voltage(self, phone):
        (phone.battery / 'current_now').unlink()
        (phone.battery / 'power_now').write_text('585000\n')
        assert pb.find_battery(phone.root) == phone.battery
        assert pb.battery_ma(phone.battery) == 150.0

    def test_no_battery(self, tmp_path):
        assert pb.find_battery(tmp_path) is None
        _write(tmp_path / 'class' / 'power_supply' / 'ac', type='Mains')
        assert pb.find_battery(tmp_path) is None

    def test_cable(self, phone):
        assert pb.on_cable(phone.root) is False
        (phone.usb / 'online').write_text('1\n')
        assert pb.on_cable(phone.root) is True

    def test_screen_state_from_connected_outputs_and_backlight(self, phone):
        display = pb.display_state(phone.root)
        assert display == {'dpms': {'card0-DSI-1': 'Off'},
                           'backlight': {'panel': 0}}
        assert pb.screen_off(display) is True
        (phone.light / 'brightness').write_text('40\n')
        assert pb.screen_off(pb.display_state(phone.root)) is False
        assert pb.screen_off({'dpms': {}, 'backlight': {}}) is None

    def test_radios(self, phone):
        assert pb.radios(phone.root) == {'wlan': 'on', 'wwan': 'soft-off'}
        _write(phone.root / 'class' / 'rfkill' / 'rfkill2', type='wwan',
               soft=0, hard=0)
        assert pb.radios(phone.root)['wwan'] == 'on'

    def test_gauge(self, phone):
        assert pb.gauge(phone.battery) == {
            'capacity_pct': 64, 'health_pct': 87.5, 'cycles': 212,
            'status': 'Discharging'}


class TestRun:
    def test_median_of_the_samples_with_conditions(self, phone):
        sleeps = []
        # The first value is what the gauge reads before the delay.
        stepper = phone.currents(900000, 100000, 400000, 110000, 105000)

        def sleep(seconds):
            sleeps.append(seconds)
            stepper(seconds)
        result = pb.run('idle', count=4, interval=5, delay=60,
                        root=phone.root, sleep=sleep, now=lambda: 0)
        assert sleeps == [60, 5, 5, 5]
        assert result['readings_ma'] == [100.0, 400.0, 110.0, 105.0]
        assert result['median_ma'] == 107.5  # the 400 mA burst barely moves it
        assert result['mad_ma'] == 5.0
        assert result['median_mw'] == 419.2
        assert result['on_cable'] is False and result['screen_off'] is True
        assert result['radios'] == {'wlan': 'on', 'wwan': 'soft-off'}
        assert pb.warnings_for(result) == ['only 4 samples (a baseline '
                                           'takes 12)']

    def test_cable_and_screen_on_are_warned(self, phone):
        (phone.usb / 'online').write_text('1\n')
        (phone.panel / 'dpms').write_text('On\n')
        result = pb.run('x', count=12, interval=0, root=phone.root,
                        sleep=lambda _s: None)
        warnings = pb.warnings_for(result)
        assert any('cable' in w for w in warnings)
        assert 'the screen was on' in warnings

    def test_no_gauge_raises(self, tmp_path):
        with pytest.raises(LookupError):
            pb.run('x', root=tmp_path, sleep=lambda _s: None)


class TestCompare:
    def base(self, median, mad=1.0, **extra):
        run = {'median_ma': median, 'mad_ma': mad, 'on_cable': False,
               'screen_off': True, 'radios': {'wwan': 'on'}}
        run.update(extra)
        return run

    def test_a_change_beyond_the_noise(self):
        report = pb.compare(self.base(100.0), self.base(80.0))
        assert report['delta_ma'] == -20.0 and report['delta_pct'] == -20.0
        assert report['significant'] is True
        assert report['conditions_differ'] == []

    def test_a_change_within_the_noise(self):
        report = pb.compare(self.base(100.0, mad=4.0), self.base(110.0))
        assert report['noise_ma'] == 12.0 and report['significant'] is False

    def test_noise_has_a_floor(self):
        report = pb.compare(self.base(50.0, mad=0), self.base(51.5, mad=0))
        assert report['noise_ma'] == 2.0 and not report['significant']

    def test_different_conditions_are_named(self):
        report = pb.compare(self.base(100.0),
                            self.base(90.0, radios={'wwan': 'soft-off'}))
        assert report['conditions_differ'] == ['radios']


class TestCommandLine:
    def test_sample_writes_json_and_warns(self, phone, tmp_path, capsys):
        out = tmp_path / 'run.json'
        code = pb.main(['sample', '--label', 'floor', '--count', '3',
                        '--interval', '0', '--out', str(out)],
                       root=phone.root, sleep=lambda _s: None)
        assert code == 0
        saved = json.loads(out.read_text())
        assert saved['label'] == 'floor' and saved['median_ma'] == 150.0
        assert 'only 3 samples' in capsys.readouterr().err

    def test_sample_without_a_battery_fails_cleanly(self, tmp_path, capsys):
        assert pb.main(['sample'], root=tmp_path,
                       sleep=lambda _s: None) == 2
        assert 'no battery' in capsys.readouterr().err

    def test_bad_count_is_refused(self, phone):
        with pytest.raises(SystemExit):
            pb.main(['sample', '--count', '0'], root=phone.root)

    def test_compare_and_row(self, phone, tmp_path, capsys):
        noon = 365 * 86400 + 43200  # 1971-01-01 12:00 UTC, any zone
        before = pb.run('before', count=12, interval=0, root=phone.root,
                        sleep=lambda _s: None, now=lambda: noon)
        after = dict(before, label='after', median_ma=120.0)
        for name, run in (('a.json', before), ('b.json', after)):
            (tmp_path / name).write_text(json.dumps(run))
        assert pb.main(['compare', str(tmp_path / 'a.json'),
                        str(tmp_path / 'b.json')]) == 0
        report = json.loads(capsys.readouterr().out)
        assert report['delta_ma'] == -30.0 and report['significant']
        assert pb.main(['row', str(tmp_path / 'a.json')]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[0].startswith('| Date | Label |')
        assert lines[2] == ('| 1971-01-01 | before | 150.0 ± 0.0 | 585 '
                            '| battery | off | wlan on, wwan soft-off '
                            '| 88% | 12 |')
