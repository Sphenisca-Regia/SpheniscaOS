#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Measure a power baseline on the phone: the battery current, sampled
from the fuel gauge, with the conditions that make a number comparable.

Run it on the phone (copy it over, or `xxdb push` it); it only reads
sysfs and changes nothing:

    python3 power_baseline.py sample --label "screen off, idle" \\
        --delay 60 --out /tmp/floor.json
    python3 power_baseline.py compare before.json after.json
    python3 power_baseline.py row floor.json      # a docs table row

`sample` waits ``--delay`` seconds (time to unplug the cable and turn
the screen off), then takes ``--count`` readings ``--interval`` seconds
apart and reports their median. The median, not the mean: a single
wake-up for a sync or a modem burst would drag a mean around. Each run
records what changes the floor: battery or cable, the display (DPMS and
backlight), the modem's radio switch, and how worn the gauge's capacity
is, so two runs taken under different conditions are not compared as if
they matched. A run on the cable is marked: the charger feeds the phone
and the battery current is not the phone's draw.

`compare` sets two runs side by side and says whether the difference is
bigger than the noise (the larger of the two runs' median absolute
deviations, times three, but at least 2 mA).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path

SYSFS = Path('/sys')
DEFAULT_COUNT = 12
DEFAULT_INTERVAL = 5.0
NOISE_FLOOR_MA = 2.0
NOISE_FACTOR = 3.0


# -- reading sysfs ----------------------------------------------------------

def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    text = _read(path)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def find_battery(root: Path = SYSFS) -> Path | None:
    """The first power supply of type Battery with a usable reading
    (current_now, or power_now with voltage_now)."""
    base = root / 'class' / 'power_supply'
    try:
        supplies = sorted(base.iterdir())
    except OSError:
        return None
    for supply in supplies:
        if _read(supply / 'type') != 'Battery':
            continue
        if (supply / 'current_now').exists() or (
                (supply / 'power_now').exists()
                and (supply / 'voltage_now').exists()):
            return supply
    return None


def on_cable(root: Path = SYSFS) -> bool:
    """True when any non-battery supply (USB, mains, wireless) is
    online."""
    base = root / 'class' / 'power_supply'
    try:
        supplies = sorted(base.iterdir())
    except OSError:
        return False
    for supply in supplies:
        if _read(supply / 'type') in (None, 'Battery'):
            continue
        if _read_int(supply / 'online') == 1:
            return True
    return False


def battery_ma(battery: Path) -> float | None:
    """The battery current in mA, positive when the battery is being
    drained. Drivers disagree on the sign of current_now, so the sign
    comes from the status; a gauge with only power_now is divided by
    the voltage."""
    raw = _read_int(battery / 'current_now')
    if raw is None:
        power = _read_int(battery / 'power_now')
        volts = _read_int(battery / 'voltage_now')
        if power is None or not volts:
            return None
        raw = int(power * 1_000_000 / volts)
    ma = abs(raw) / 1000.0
    status = _read(battery / 'status') or ''
    return -ma if status == 'Charging' else ma


def display_state(root: Path = SYSFS) -> dict:
    """DPMS of each connected DRM connector, and each backlight's
    brightness."""
    state: dict = {'dpms': {}, 'backlight': {}}
    drm = root / 'class' / 'drm'
    try:
        connectors = sorted(drm.iterdir())
    except OSError:
        connectors = []
    for connector in connectors:
        if _read(connector / 'status') != 'connected':
            continue
        dpms = _read(connector / 'dpms')
        if dpms is not None:
            state['dpms'][connector.name] = dpms
    lights = root / 'class' / 'backlight'
    try:
        backlights = sorted(lights.iterdir())
    except OSError:
        backlights = []
    for light in backlights:
        level = _read_int(light / 'brightness')
        if level is not None:
            state['backlight'][light.name] = level
    return state


def screen_off(display: dict) -> bool | None:
    """True when every connector is off and every backlight is at 0;
    None when there is nothing to tell by."""
    dpms = list(display.get('dpms', {}).values())
    lights = list(display.get('backlight', {}).values())
    if not dpms and not lights:
        return None
    return (all(v.lower() != 'on' for v in dpms)
            and all(level == 0 for level in lights))


def radios(root: Path = SYSFS) -> dict:
    """rfkill switches by type: 'on', 'soft-off' or 'hard-off'. When a
    type has several switches, any one that is on makes it on."""
    found: dict = {}
    base = root / 'class' / 'rfkill'
    try:
        switches = sorted(base.iterdir())
    except OSError:
        return found
    rank = {'on': 2, 'soft-off': 1, 'hard-off': 0}
    for switch in switches:
        kind = _read(switch / 'type')
        if kind is None:
            continue
        if _read_int(switch / 'hard') == 1:
            value = 'hard-off'
        elif _read_int(switch / 'soft') == 1:
            value = 'soft-off'
        else:
            value = 'on'
        if rank[value] >= rank.get(found.get(kind, 'hard-off'), 0):
            found[kind] = value
    return found


def gauge(battery: Path) -> dict:
    """The gauge's idea of the battery: how full, and how much of the
    design capacity it still credits (a worn or uncalibrated gauge
    reads a different current for the same load)."""
    info: dict = {}
    capacity = _read_int(battery / 'capacity')
    if capacity is not None:
        info['capacity_pct'] = capacity
    for full, design in (('charge_full', 'charge_full_design'),
                         ('energy_full', 'energy_full_design')):
        now = _read_int(battery / full)
        new = _read_int(battery / design)
        if now and new:
            info['health_pct'] = round(100.0 * now / new, 1)
            break
    cycles = _read_int(battery / 'cycle_count')
    if cycles is not None:
        info['cycles'] = cycles
    status = _read(battery / 'status')
    if status is not None:
        info['status'] = status
    return info


# -- one run ----------------------------------------------------------------

def mad(values: list[float]) -> float:
    """Median absolute deviation."""
    if not values:
        return 0.0
    middle = statistics.median(values)
    return statistics.median(abs(v - middle) for v in values)


def sample(battery: Path, count: int, interval: float,
           sleep: Callable[[float], None] = time.sleep) -> list[float]:
    """``count`` readings ``interval`` seconds apart; a reading the
    gauge could not give is skipped."""
    readings: list[float] = []
    for i in range(count):
        if i:
            sleep(interval)
        value = battery_ma(battery)
        if value is not None:
            readings.append(value)
    return readings


def run(label: str, count: int = DEFAULT_COUNT,
        interval: float = DEFAULT_INTERVAL, delay: float = 0.0,
        root: Path = SYSFS,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time) -> dict:
    """One measurement, as a JSON-ready dict. Raises LookupError when
    there is no battery gauge to read."""
    battery = find_battery(root)
    if battery is None:
        raise LookupError('no battery with current_now or power_now')
    if delay > 0:
        sleep(delay)
    started = now()
    display = display_state(root)
    cable = on_cable(root)
    readings = sample(battery, count, interval, sleep)
    if not readings:
        raise LookupError(f'{battery.name}: the gauge gave no readings')
    voltage = _read_int(battery / 'voltage_now')
    median_ma = statistics.median(readings)
    result = {
        'label': label,
        'started': time.strftime('%Y-%m-%dT%H:%M:%S',
                                 time.localtime(started)),
        'battery': battery.name,
        'samples': len(readings),
        'interval_s': interval,
        'median_ma': round(median_ma, 1),
        'mad_ma': round(mad(readings), 1),
        'min_ma': round(min(readings), 1),
        'max_ma': round(max(readings), 1),
        'readings_ma': [round(v, 1) for v in readings],
        'on_cable': cable,
        'screen_off': screen_off(display),
        'display': display,
        'radios': radios(root),
        'gauge': gauge(battery),
    }
    if voltage:
        result['voltage_v'] = round(voltage / 1_000_000, 3)
        result['median_mw'] = round(median_ma * voltage / 1_000_000, 1)
    return result


def warnings_for(result: dict) -> list[str]:
    """What makes this run a poor baseline."""
    found = []
    if result.get('on_cable'):
        found.append('on the cable: the charger feeds the phone, so this '
                     'is not its draw')
    if result.get('screen_off') is False:
        found.append('the screen was on')
    if result.get('samples', 0) < DEFAULT_COUNT:
        found.append(f'only {result.get("samples", 0)} samples '
                     f'(a baseline takes {DEFAULT_COUNT})')
    status = result.get('gauge', {}).get('status')
    if status == 'Full':
        found.append('the battery reads Full: some gauges report 0 mA '
                     'until it drops')
    return found


# -- comparing and reporting ------------------------------------------------

def _conditions(result: dict) -> dict:
    return {'on_cable': result.get('on_cable'),
            'screen_off': result.get('screen_off'),
            'radios': result.get('radios', {})}


def compare(before: dict, after: dict) -> dict:
    """``after`` minus ``before``, whether that beats the noise, and
    which conditions differ between the two runs."""
    delta = after['median_ma'] - before['median_ma']
    noise = max(NOISE_FLOOR_MA,
                NOISE_FACTOR * max(before.get('mad_ma', 0.0),
                                   after.get('mad_ma', 0.0)))
    differs = [key for key, value in _conditions(before).items()
               if _conditions(after)[key] != value]
    pct = (100.0 * delta / before['median_ma']
           if before['median_ma'] else None)
    return {'before_ma': before['median_ma'], 'after_ma': after['median_ma'],
            'delta_ma': round(delta, 1),
            'delta_pct': None if pct is None else round(pct, 1),
            'noise_ma': round(noise, 1),
            'significant': abs(delta) > noise,
            'conditions_differ': differs}


def _radio_note(radios_: dict) -> str:
    if not radios_:
        return 'no rfkill'
    return ', '.join(f'{kind} {state}'
                     for kind, state in sorted(radios_.items()))


def table_row(result: dict) -> str:
    """One row for docs/power-baselines.md."""
    gauge_ = result.get('gauge', {})
    health = gauge_.get('health_pct')
    screen = {True: 'off', False: 'on', None: '?'}[result.get('screen_off')]
    cells = [
        result.get('started', '')[:10],
        result.get('label', ''),
        f'{result["median_ma"]:.1f} ± {result.get("mad_ma", 0):.1f}',
        (f'{result["median_mw"]:.0f}' if 'median_mw' in result else '–'),
        'cable' if result.get('on_cable') else 'battery',
        screen,
        _radio_note(result.get('radios', {})),
        (f'{health:.0f}%' if health is not None else '–'),
        str(result.get('samples', 0)),
    ]
    return '| ' + ' | '.join(cells) + ' |'


TABLE_HEADER = ('| Date | Label | mA (median ± MAD) | mW | Power | Screen '
                '| Radios | Gauge health | Samples |\n'
                '|---|---|---|---|---|---|---|---|---|')


# -- command line -----------------------------------------------------------

def _load(path: str) -> dict:
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def main(argv: list[str] | None = None, root: Path = SYSFS,
         sleep: Callable[[float], None] = time.sleep) -> int:
    parser = argparse.ArgumentParser(
        prog='power_baseline',
        description='Measure and compare battery-current baselines.')
    sub = parser.add_subparsers(dest='command', required=True)
    take = sub.add_parser('sample', help='take one measurement')
    take.add_argument('--label', default='baseline')
    take.add_argument('--count', type=int, default=DEFAULT_COUNT)
    take.add_argument('--interval', type=float, default=DEFAULT_INTERVAL)
    take.add_argument('--delay', type=float, default=0.0,
                      help='seconds to wait first (unplug, screen off)')
    take.add_argument('--out', help='write the JSON here as well')
    cmp_ = sub.add_parser('compare', help='compare two saved runs')
    cmp_.add_argument('before')
    cmp_.add_argument('after')
    row = sub.add_parser('row', help='print saved runs as table rows')
    row.add_argument('runs', nargs='+')
    args = parser.parse_args(argv)

    if args.command == 'sample':
        if args.count < 1 or args.interval < 0 or args.delay < 0:
            parser.error('--count must be at least 1; --interval and '
                         '--delay cannot be negative')
        try:
            result = run(args.label, args.count, args.interval, args.delay,
                         root=root, sleep=sleep)
        except LookupError as exc:
            print(f'power_baseline: {exc}', file=sys.stderr)
            return 2
        text = json.dumps(result, indent=2, sort_keys=True)
        if args.out:
            Path(args.out).write_text(text + '\n', encoding='utf-8')
        print(text)
        for warning in warnings_for(result):
            print(f'warning: {warning}', file=sys.stderr)
        return 0
    if args.command == 'compare':
        report = compare(_load(args.before), _load(args.after))
        print(json.dumps(report, indent=2, sort_keys=True))
        if report['conditions_differ']:
            print('warning: the runs differ in '
                  + ', '.join(report['conditions_differ']), file=sys.stderr)
        return 0
    print(TABLE_HEADER)
    for path in args.runs:
        print(table_row(_load(path)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
