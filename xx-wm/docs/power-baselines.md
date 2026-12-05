# Power baselines

How XX-WM measures what the phone draws, and the floors measured so far.
`settings_battery_use.py` estimates per-app use from CPU time; this page is
about measuring the whole phone.

## Method

1. Charge to between 40% and 90%. Some gauges report 0 mA while the
   battery reads Full, and a near-empty battery sags.
2. Connect over Wi-Fi, never USB networking. The cable charges the phone,
   and a charging phone's battery current is not its draw.
3. Copy `tools/power_baseline.py` to the phone and start
   `python3 power_baseline.py sample --label "<what>" --delay 60 --out <run>.json`.
4. Unplug, set the state under test (for a floor: power key, screen off),
   and leave the phone alone until the run prints.
5. Keep the JSON. `power_baseline.py row` turns runs into rows for the
   table below; `compare before.json after.json` says whether a change is
   bigger than the noise and names any conditions that differ.

The tool takes 12 readings 5 s apart and reports the median and the
median absolute deviation (MAD). It uses the median because one modem
burst or sync wake would move a mean. Two runs count as different only
if their medians differ by more than three times the larger MAD, and at
least 2 mA.

Each run records:

- **battery or cable**;
- **screen**: DPMS of each connected output and the backlight level;
- **radios**: rfkill per type (wlan, wwan, bluetooth). A modem that is
  registered draws more than one that is searching, and more again than
  one that is off;
- **gauge**: charge level, health (full charge against design) and cycle
  count. A worn or freshly replaced battery reads differently until the
  gauge has relearned it.

A floor only means something next to these. When a row's conditions
differ from the row it is compared with, say so in the label.

## Floors

Add rows with `power_baseline.py row`. Phones and builds are named in the
label.

| Date | Label | mA (median ± MAD) | mW | Power | Screen | Radios | Gauge health | Samples |
|---|---|---|---|---|---|---|---|---|

None yet: the first runs are a todo.md item.
