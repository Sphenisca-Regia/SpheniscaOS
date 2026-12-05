# SPDX-License-Identifier: MPL-2.0 AND MIT
#
# The Wi-Fi and Bluetooth detail panels' rules (row building and sorting,
# status lines, what a tap and a hold do, failure wording, the pairing
# prompts and input checks, the device-kind glyphs) follow a quick-settings
# shade released under the MIT licence (see xx-wm/THIRD_PARTY.md):
#
#   Copyright (c) 2026 Derek Ross
#
#   Permission is hereby granted, free of charge, to any person obtaining a
#   copy of this software and associated documentation files (the
#   "Software"), to deal in the Software without restriction, including
#   without limitation the rights to use, copy, modify, merge, publish,
#   distribute, sublicense, and/or sell copies of the Software, and to
#   permit persons to whom the Software is furnished to do so, subject to
#   the following conditions:
#
#   The above copyright notice and this permission notice shall be included
#   in all copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
#   OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
#   MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
#   IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
#   CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
#   TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
#   SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
#
# XX-WM's own parts (the GTK panels, the NetworkManager and BlueZ calls
# through system_settings, the monochrome look) are MPL-2.0.
"""The shade's detail panels: the Wi-Fi and Bluetooth lists that open in
the sheet from a tile's chevron.

The top half is pure: rows, sorting, status text, actions and messages,
tested without GTK. The bottom half draws them. Every NetworkManager and
BlueZ call goes through ``system_settings`` on a worker (``spawn``) and
comes back to the main loop through ``post``; a panel that has been closed
ignores late results.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk  # noqa: E402

import shade_model  # noqa: E402
import shade_tiles  # noqa: E402
from shell_log import log_exc  # noqa: E402


def _g(code: int) -> str:
    return chr(code)


GLYPH_BACK = _g(0xF004D)       # md-arrow_left
GLYPH_LOCK = _g(0xF033E)       # md-lock
GLYPH_CHECK = _g(0xF012C)      # md-check
GLYPH_REFRESH = _g(0xF0450)    # md-refresh

# How long a Bluetooth scan runs, and how often the list is re-read while it
# does. Wi-Fi rescans once per opening.
BT_SCAN_S = 12
BT_POLL_MS = 2000
# Bigger lists scroll inside the sheet.
LIST_MAX_PX = 340


# ------------------------------------------------------------------ Wi-Fi

@dataclass(frozen=True)
class WifiRow:
    ssid: str
    signal: int
    security: str
    secured: bool
    connected: bool
    known: bool
    enterprise: bool


def signal_bucket(percent) -> int:
    """0..4, the same steps as the tile's bars."""
    try:
        value = float(percent)
    except (TypeError, ValueError):
        value = 0.0
    if value != value:  # NaN
        value = 0.0
    return max(0, min(4, math.ceil(value / 20) - 1))


def _secured(security: str) -> bool:
    text = (security or '').strip().lower()
    return bool(text) and text not in ('open', '--', 'none')


def wifi_rows(networks, saved=()) -> tuple[list[WifiRow], list[WifiRow]]:
    """(connected, available). One row per SSID (the strongest, or the one
    in use); hidden networks dropped; available sorted by signal, then by
    name."""
    known = {s for s in (saved or ()) if s}
    best: dict[str, WifiRow] = {}
    for net in networks or ():
        ssid = (getattr(net, 'ssid', '') or '').strip()
        if not ssid:
            continue
        security = getattr(net, 'security', '') or ''
        try:
            signal = int(getattr(net, 'signal', 0) or 0)
        except (TypeError, ValueError):
            signal = 0
        in_use = bool(getattr(net, 'in_use', False))
        old = best.get(ssid)
        row = WifiRow(
            ssid=ssid, signal=max(signal, old.signal if old else 0),
            security=security, secured=_secured(security),
            connected=in_use or bool(old and old.connected),
            known=ssid in known,
            enterprise='802.1X' in security.upper())
        best[ssid] = row
    connected = [r for r in best.values() if r.connected]
    available = sorted((r for r in best.values() if not r.connected),
                       key=lambda r: (-r.signal, r.ssid.casefold()))
    return connected, available


def saved_out_of_range(saved, networks) -> list[str]:
    seen = {(getattr(n, 'ssid', '') or '').strip() for n in networks or ()}
    return sorted((s for s in saved or () if s and s not in seen),
                  key=str.casefold)


def wifi_entries(networks, saved, wifi_on: bool, scanning: bool = False):
    """The panel's one flat list: ('header', text), ('network', WifiRow),
    ('saved', ssid) and ('note', text)."""
    if not wifi_on:
        return [('note', 'Wi-Fi is off')]
    connected, available = wifi_rows(networks, saved)
    out: list[tuple] = []
    if connected:
        out.append(('header', 'Connected'))
        out.extend(('network', r) for r in connected)
    out.append(('header', 'Available networks'))
    if available:
        out.extend(('network', r) for r in available)
    else:
        out.append(('note', 'Searching for networks…' if scanning
                    else 'No networks found'))
    away = saved_out_of_range(saved, networks)
    if away:
        out.append(('header', 'Saved, not in range'))
        out.extend(('saved', s) for s in away)
    return out


def wifi_tap(row: WifiRow) -> str:
    """'details' (connected), 'settings' (802.1X sign-in lives there),
    'connect' (open or saved) or 'password'."""
    if row.connected:
        return 'details'
    if row.enterprise and not row.known:
        return 'settings'
    if row.known or not row.secured:
        return 'connect'
    return 'password'


def wifi_hold_actions(row: WifiRow) -> list[str]:
    out = []
    if row.connected:
        out.append('disconnect')
    if row.known or row.connected:
        out.append('forget')
    return out


def wifi_status(row: WifiRow, pending: str | None = None) -> str:
    if pending == 'connect':
        return 'Connecting…'
    if pending == 'disconnect':
        return 'Disconnecting…'
    if pending == 'forget':
        return 'Forgetting…'
    if row.connected:
        return 'Connected'
    if row.known:
        return 'Saved'
    if row.enterprise:
        return 'Sign-in in Settings'
    return 'Secured' if row.secured else 'Open'


def wifi_failure(message: str) -> str:
    text = message or ''
    if re.search(r'secrets were required|802-1x|psk|password|authentication',
                 text, re.I):
        return 'Wrong password'
    if re.search(r'no network with ssid', text, re.I):
        return 'Network out of range'
    return "Couldn't connect"


def valid_wifi_password(text: str) -> bool:
    """WPA-PSK: 8 to 63 characters, or exactly 64 hex digits."""
    value = text or ''
    if 8 <= len(value) <= 63:
        return True
    return len(value) == 64 and re.fullmatch(r'[0-9a-fA-F]{64}', value) is not None


# -------------------------------------------------------------- Bluetooth

BT_GLYPHS = {
    'headphones': _g(0xF02CB),
    'speaker': _g(0xF04C3),
    'keyboard': _g(0xF030C),
    'mouse': _g(0xF037D),
    'gamepad': _g(0xF0297),
    'phone': _g(0xF011C),
    'computer': _g(0xF0322),
    'watch': _g(0xF0589),
    'generic': _g(0xF00AF),
}


def _kind_from_appearance(appearance) -> str:
    try:
        value = int(appearance)
    except (TypeError, ValueError):
        return ''
    if value <= 0:
        return ''
    category, sub = value >> 6, value & 0x3F
    if category == 1:
        return 'phone'
    if category == 2:
        return 'computer'
    if category == 3:
        return 'watch'
    if category == 15:
        return {1: 'keyboard', 2: 'mouse', 3: 'gamepad', 4: 'gamepad'}.get(sub, '')
    if category == 33:
        return 'speaker'
    if category == 37:
        return 'headphones'
    return ''


def _kind_from_class(cls) -> str:
    try:
        value = int(cls)
    except (TypeError, ValueError):
        return ''
    if value <= 0:
        return ''
    major, minor = (value >> 8) & 0x1F, (value >> 2) & 0x3F
    if major == 1:
        return 'computer'
    if major == 2:
        return 'phone'
    if major == 4:
        return 'headphones' if minor in (1, 2, 6) else 'speaker'
    if major == 5:
        peripheral, kind = (value >> 6) & 0x3, minor & 0x0F
        if kind in (1, 2):
            return 'gamepad'
        if peripheral in (1, 3):
            return 'keyboard'
        if peripheral == 2:
            return 'mouse'
        return ''
    if major == 7 and minor == 1:
        return 'watch'
    return ''


def _kind_from_icon(icon) -> str:
    name = str(icon or '')
    for pattern, kind in ((r'headset|headphone|earbud', 'headphones'),
                          (r'^audio|speaker|multimedia-player', 'speaker'),
                          (r'keyboard', 'keyboard'),
                          (r'mouse|tablet', 'mouse'),
                          (r'gaming|joystick', 'gamepad'),
                          (r'phone', 'phone'),
                          (r'computer|laptop', 'computer'),
                          (r'watch', 'watch')):
        if re.search(pattern, name):
            return kind
    return ''


def device_kind(icon='', appearance=0, cls=0) -> str:
    return (_kind_from_appearance(appearance) or _kind_from_class(cls)
            or _kind_from_icon(icon) or 'generic')


def device_glyph(dev) -> str:
    return BT_GLYPHS[device_kind(getattr(dev, 'icon', ''),
                                 getattr(dev, 'appearance', 0),
                                 getattr(dev, 'cls', 0))]


_ADDRESS = re.compile(r'^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$', re.I)


def is_address_like(value) -> bool:
    return _ADDRESS.match(str(value or '').strip()) is not None


def device_label(dev) -> str:
    """The Alias (a rename), else the Name; '' when only the address is
    known."""
    for value in (getattr(dev, 'alias', ''), getattr(dev, 'name', '')):
        text = str(value or '').strip()
        if text and not is_address_like(text):
            return text
    return ''


def bt_lists(devices):
    """(paired, available, unnamed): paired with the connected ones first,
    then by name; the rest by signal; devices with no name apart."""
    paired, available, unnamed = [], [], []
    for dev in devices or ():
        if not getattr(dev, 'address', ''):
            continue
        if dev.paired or dev.connected:
            paired.append(dev)
        elif device_label(dev):
            available.append(dev)
        else:
            unnamed.append(dev)
    paired.sort(key=lambda d: (not d.connected,
                               (device_label(d) or d.address).casefold()))

    def _by_signal(dev):
        rssi = getattr(dev, 'rssi', None)
        return (-(rssi if rssi is not None else -999),
                (device_label(dev) or dev.address).casefold())
    available.sort(key=_by_signal)
    unnamed.sort(key=_by_signal)
    return paired, available, unnamed


def bt_entries(devices, powered: bool, scanning: bool = False,
               show_unnamed: bool = False):
    """('header', text), ('device', dev), ('more', count), ('note', text)."""
    if not powered:
        return [('note', 'Bluetooth is off')]
    paired, available, unnamed = bt_lists(devices)
    out: list[tuple] = []
    if paired:
        out.append(('header', 'Paired devices'))
        out.extend(('device', d) for d in paired)
    out.append(('header', 'Available devices'))
    shown = available + (unnamed if show_unnamed else [])
    out.extend(('device', d) for d in shown)
    if not shown:
        out.append(('note', 'Searching for devices…' if scanning
                    else 'No devices found'))
    if unnamed and not show_unnamed:
        out.append(('more', len(unnamed)))
    return out


def more_text(count: int) -> str:
    return f'Show {count} unnamed device' + ('' if count == 1 else 's')


def bt_tap(dev) -> str:
    """'actions' for a connected device, 'connect' for a paired one,
    'pair' otherwise."""
    if dev.connected:
        return 'actions'
    return 'connect' if dev.paired else 'pair'


def bt_hold_actions(dev) -> list[str]:
    if not (dev.paired or dev.connected):
        return []
    return ['disconnect' if dev.connected else 'connect', 'rename', 'forget']


def bt_status(dev, pending: str | None = None) -> str:
    if pending == 'pair':
        return 'Pairing…'
    if pending == 'connect':
        return 'Connecting…'
    if pending == 'disconnect':
        return 'Disconnecting…'
    if pending == 'forget':
        return 'Forgetting…'
    if dev.connected:
        battery = getattr(dev, 'battery', None)
        return 'Connected' + (f' · {battery}%' if battery is not None else '')
    if dev.paired:
        return 'Paired'
    return '' if device_label(dev) else 'No name'


def bt_error(op: str, message: str) -> str:
    text = message or ''
    rules = (
        (r'AuthenticationCanceled', 'Pairing canceled'),
        (r'AuthenticationRejected|Error\.Rejected', 'Pairing rejected'),
        (r'AuthenticationFailed', 'Pairing failed. Check the code'),
        (r'AuthenticationTimeout', 'Pairing timed out'),
        (r'page-timeout|Page Timeout|Host is down|DoesNotExist|UnknownObject',
         'Device out of range'),
        (r'refused', 'Connection refused'),
        (r'profile-unavailable', 'Paired. Nothing to connect to'),
        (r'NotReady|not powered', 'Bluetooth is off'),
        (r'InProgress', 'Already in progress'),
    )
    for pattern, wording in rules:
        if re.search(pattern, text, re.I):
            return wording
    if re.search(r'NoReply|Timeout', text, re.I):
        return 'Pairing timed out' if op == 'pair' else 'Connection timed out'
    if re.search(r'ConnectionAttemptFailed', text):
        return "Couldn't connect. Is it in range?"
    if op == 'disconnect':
        return "Couldn't disconnect"
    return 'Pairing failed' if op == 'pair' else "Couldn't connect"


def is_harmless(message: str) -> bool:
    """Errors that mean the job is already done."""
    return re.search(r'AlreadyExists|AlreadyConnected|NotConnected',
                     message or '') is not None


@dataclass(frozen=True)
class PairPrompt:
    title: str
    body: str
    entry: str      # '', 'pin' or 'passkey'
    confirm: bool   # True: Pair / Cancel; False: a code to read, OK only


def pair_prompt(method: str, name: str, detail: str = '') -> PairPrompt:
    who = name or 'this device'
    if method == 'RequestConfirmation':
        return PairPrompt(f'Pair with {who}?',
                          f'Make sure this code shows on both devices: '
                          f'{pad_passkey(detail)}', '', True)
    if method == 'RequestPinCode':
        return PairPrompt(f'Pair with {who}?',
                          "Enter the device's PIN (often 0000 or 1234).",
                          'pin', True)
    if method == 'RequestPasskey':
        return PairPrompt(f'Pair with {who}?',
                          'Enter the 6-digit passkey shown on the device.',
                          'passkey', True)
    if method in ('DisplayPinCode', 'DisplayPasskey'):
        return PairPrompt(f'Pair with {who}',
                          f'Type {pad_passkey(detail) if method == "DisplayPasskey" else detail} '
                          f'on {who}, then press Enter there.', '', False)
    return PairPrompt(f'Pair with {who}?', '', '', True)


def valid_pair_input(kind: str, text: str) -> bool:
    value = (text or '').strip()
    if kind == 'pin':
        return 1 <= len(value) <= 16
    if kind == 'passkey':
        return re.fullmatch(r'[0-9]{1,6}', value) is not None
    return True


def pad_passkey(value) -> str:
    text = str(value or '').strip()
    return text.zfill(6) if text.isdigit() else text


# ------------------------------------------------------------------ panels

def _label(text: str, css: str, xalign: float = 0.0) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=xalign)
    lbl.add_css_class(css)
    return lbl


def _attach_osk(entry) -> None:
    """Raise the on-screen keyboard while ``entry`` has focus (the shade
    already holds the layer keyboard while it is open)."""
    try:
        import osk
        osk.attach(entry, on_show=lambda: osk.set_visible(True),
                   on_hide=lambda: osk.set_visible(False))
    except Exception:
        log_exc('shade_panels._attach_osk')


def _hide_osk() -> None:
    try:
        import osk
        osk.set_visible(False)
    except Exception:
        log_exc('shade_panels._hide_osk')


class _Panel:
    """A back header with a title, a power switch and a Settings button; a
    message line; a scrolled list; an inline prompt area."""

    title = ''

    def __init__(self, on_back, on_open_settings, spawn, post, on_changed):
        self._on_back = on_back
        self._on_open_settings = on_open_settings
        self._spawn = spawn
        self._post = post
        self._on_changed = on_changed
        self._closed = False
        self._timers: list[int] = []
        self._pending: dict[str, str] = {}
        self._syncing_switch = False
        self._switch_state: bool | None = None
        self._has_entry = False

        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.root.add_css_class('qa-panel')
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        head.add_css_class('qa-panel-head')
        head.append(shade_tiles.glyph_button(GLYPH_BACK, 'Back', self._back))
        title = _label(self.title, 'qa-panel-title')
        title.set_hexpand(True)
        head.append(title)
        self.switch = Gtk.Switch()
        self.switch.set_valign(Gtk.Align.CENTER)
        self.switch.set_tooltip_text(f'{self.title} on or off')
        self.switch.connect('notify::active', self._on_switch)
        head.append(self.switch)
        head.append(shade_tiles.glyph_button(
            shade_model.GLYPH_SETTINGS, f'{self.title} settings',
            self._settings))
        self.root.append(head)

        self.message = _label('', 'qa-panel-message')
        self.message.set_wrap(True)
        self.message.set_visible(False)
        self.root.append(self.message)

        self.prompt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.prompt.add_css_class('qa-panel-prompt')
        self.prompt.set_visible(False)
        self.root.append(self.prompt)

        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.list.add_css_class('qa-panel-list')
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(LIST_MAX_PX)
        scroller.set_child(self.list)
        self.root.append(scroller)

    # ---- plumbing

    def _back(self) -> None:
        if self._on_back is not None:
            self._on_back()

    def _settings(self) -> None:
        if self._on_open_settings is not None:
            self._on_open_settings()

    def _work(self, job, done) -> None:
        """Run ``job`` on a worker; ``done(result)`` on the main loop unless
        the panel has closed by then."""
        def _deliver(result) -> bool:
            if not self._closed:
                try:
                    done(result)
                except Exception:
                    log_exc(f'{type(self).__name__}._work: done')
            return False

        def _run() -> None:
            try:
                result = job()
            except Exception:
                log_exc(f'{type(self).__name__}._work: job')
                result = None
            self._post(_deliver, result)

        self._spawn(_run)

    def _changed(self) -> None:
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:
                log_exc(f'{type(self).__name__}._changed')

    def _every(self, ms: int, fn) -> None:
        def _tick() -> bool:
            if self._closed:
                return False
            return bool(fn())
        try:
            self._timers.append(GLib.timeout_add(ms, _tick))
        except Exception:
            log_exc(f'{type(self).__name__}._every')

    def close(self) -> None:
        self._closed = True
        if self._has_entry:
            self._has_entry = False
            _hide_osk()
        for source in self._timers:
            try:
                GLib.source_remove(source)
            except Exception:
                log_exc(f'{type(self).__name__}.close: source_remove')
        self._timers = []

    def say(self, text: str) -> None:
        self.message.set_label(text or '')
        self.message.set_visible(bool(text))

    def set_switch(self, on: bool | None) -> None:
        self._switch_state = bool(on)
        self._syncing_switch = True
        try:
            self.switch.set_sensitive(on is not None)
            self.switch.set_active(bool(on))
        finally:
            self._syncing_switch = False

    def _on_switch(self, switch, _pspec) -> None:
        active = bool(switch.get_active())
        # Only a change the user made: not our own set_switch, and not a
        # repeat of the state we already show.
        if self._syncing_switch or active == self._switch_state:
            return
        self._switch_state = active
        self.set_power(active)

    def set_power(self, on: bool) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    # ---- drawing

    def clear_prompt(self) -> None:
        if self._has_entry:
            self._has_entry = False
            _hide_osk()
        shade_tiles.clear(self.prompt)
        self.prompt.set_visible(False)

    def show_prompt(self, title: str, body: str, buttons, entry=None) -> None:
        """``buttons``: [(label, callback)]. ``entry``: a widget placed
        between the text and the buttons."""
        shade_tiles.clear(self.prompt)
        self.prompt.append(_label(title, 'qa-panel-prompt-title'))
        if body:
            text = _label(body, 'qa-panel-prompt-body')
            text.set_wrap(True)
            self.prompt.append(text)
        if entry is not None:
            self.prompt.append(entry)
            self._has_entry = True
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_halign(Gtk.Align.END)
        for label, callback in buttons:
            row.append(shade_tiles.text_button(label, '', callback))
        self.prompt.append(row)
        self.prompt.set_visible(True)

    def add_header(self, text: str) -> None:
        self.list.append(_label(text, 'qa-panel-section'))

    def add_note(self, text: str) -> None:
        self.list.append(_label(text, 'qa-panel-note'))

    def add_row(self, glyph: str, name: str, status: str, trailing: str = '',
                on_tap=None, on_hold=None, active: bool = False):
        btn = Gtk.Button()
        btn.add_css_class('qa-panel-row')
        if active:
            btn.add_css_class('active')
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        line.append(_label(glyph, 'qa-panel-glyph', 0.5))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        texts.set_hexpand(True)
        texts.set_valign(Gtk.Align.CENTER)
        texts.append(shade_tiles._ellipsize(_label(name, 'qa-panel-name')))
        if status:
            texts.append(shade_tiles._ellipsize(
                _label(status, 'qa-panel-status')))
        line.append(texts)
        if trailing:
            line.append(_label(trailing, 'qa-panel-trailing', 1.0))
        btn.set_child(line)
        if on_tap is not None:
            btn.connect('clicked', lambda _b: on_tap())
        if on_hold is not None:
            try:
                hold = Gtk.GestureLongPress.new()
                hold.set_touch_only(False)
                hold.set_delay_factor(shade_model.LONG_PRESS_MS / 500.0)
                hold.connect('pressed', self._held, on_hold)
                btn.add_controller(hold)
            except Exception:
                log_exc(f'{type(self).__name__}.add_row: long press')
        self.list.append(btn)
        return btn


    @staticmethod
    def _held(gesture, _x, _y, on_hold) -> None:
        # Claimed, so the release that ends the hold is not also a tap.
        try:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        except Exception:
            log_exc('shade_panels._held: set_state')
        on_hold()


class WifiPanel(_Panel):
    title = 'Wi-Fi'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enabled: bool | None = None
        self.networks: list = []
        self.saved: list[str] = []
        self.scanning = False
        self._scanned = False

    # ---- data

    def refresh(self) -> None:
        import system_settings

        def _load():
            enabled = system_settings.wifi_enabled()
            nets = system_settings.list_wifi() if enabled else []
            saved = system_settings.saved_wifi_ssids() or []
            return enabled, nets, saved
        self._work(_load, self._loaded)

    def _loaded(self, result) -> None:
        if result is None:
            self.say("Couldn't read Wi-Fi")
            return
        enabled, nets, saved = result
        self.enabled = enabled
        self.networks = list(nets or [])
        self.saved = list(saved or [])
        self.set_switch(enabled)
        if enabled is None:
            self.say('Wi-Fi is unavailable')
        self.render()
        if enabled and not self._scanned:
            self._scanned = True
            self.rescan()

    def rescan(self) -> None:
        import system_settings

        self.scanning = True
        self.render()

        def _done(nets) -> None:
            self.scanning = False
            if nets is not None:
                self.networks = list(nets)
            self.render()
        self._work(lambda: system_settings.list_wifi(rescan=True), _done)

    def set_power(self, on: bool) -> None:
        import system_settings

        self.say('Turning Wi-Fi on…' if on else 'Turning Wi-Fi off…')

        def _done(ok) -> None:
            self.say('' if ok else "Couldn't switch Wi-Fi")
            self._scanned = False
            self._changed()
            self.refresh()
        self._work(lambda: system_settings.set_wifi_enabled(on), _done)

    # ---- drawing

    def render(self) -> None:
        shade_tiles.clear(self.list)
        for kind, value in wifi_entries(self.networks, self.saved,
                                        bool(self.enabled), self.scanning):
            if kind == 'header':
                self.add_header(value)
            elif kind == 'note':
                self.add_note(value)
            elif kind == 'saved':
                self.add_row(shade_model.WIFI_BARS[0], value, 'Saved',
                             on_hold=lambda s=value: self._hold_saved(s))
            else:
                row = value
                self.add_row(
                    shade_model.WIFI_BARS[signal_bucket(row.signal)],
                    row.ssid, wifi_status(row, self._pending.get(row.ssid)),
                    GLYPH_LOCK if row.secured else '',
                    on_tap=lambda r=row: self.tap(r),
                    on_hold=lambda r=row: self.hold(r),
                    active=row.connected)

    # ---- actions

    def tap(self, row: WifiRow) -> None:
        action = wifi_tap(row)
        if action == 'details':
            self.hold(row)
        elif action == 'settings':
            self._settings()
        elif action == 'connect':
            self.connect(row.ssid, None, row.security)
        else:
            self.ask_password(row)

    def hold(self, row: WifiRow) -> None:
        actions = wifi_hold_actions(row)
        if not actions:
            self.tap(row)
            return
        buttons = []
        if 'disconnect' in actions:
            buttons.append(('Disconnect', lambda: self.disconnect(row.ssid)))
        if 'forget' in actions:
            buttons.append(('Forget', lambda: self.forget(row.ssid)))
        buttons.append(('Cancel', self.clear_prompt))
        self.show_prompt(row.ssid, wifi_status(row), buttons)

    def _hold_saved(self, ssid: str) -> None:
        self.show_prompt(ssid, 'Saved, not in range',
                         [('Forget', lambda: self.forget(ssid)),
                          ('Cancel', self.clear_prompt)])

    def ask_password(self, row: WifiRow) -> None:
        entry = Gtk.PasswordEntry()
        _attach_osk(entry)
        entry.set_show_peek_icon(True)
        entry.add_css_class('qa-panel-entry')

        def _go(*_a) -> None:
            text = entry.get_text()
            if not valid_wifi_password(text):
                self.say('A Wi-Fi password is 8 to 63 characters')
                return
            self.connect(row.ssid, text, row.security)
        entry.connect('activate', _go)
        self.show_prompt(f'Password for {row.ssid}', '',
                         [('Cancel', self.clear_prompt), ('Connect', _go)],
                         entry=entry)
        try:
            entry.grab_focus()
        except Exception:
            log_exc('WifiPanel.ask_password: grab_focus')

    def _run_action(self, ssid: str, op: str, job, on_fail=None) -> None:
        self.clear_prompt()
        self._pending[ssid] = op
        self.say('')
        self.render()

        def _done(result) -> None:
            self._pending.pop(ssid, None)
            ok, msg = result if result else (False, '')
            if not ok:
                if on_fail is not None:
                    on_fail(msg)
                else:
                    self.say(msg or f"Couldn't {op}")
            self._changed()
            self.refresh()
        self._work(job, _done)

    def connect(self, ssid: str, password: str | None, security: str = '') -> None:
        import system_settings

        row = next((r for r in wifi_rows(self.networks, self.saved)[1]
                    if r.ssid == ssid), None)

        def _failed(msg: str) -> None:
            wording = wifi_failure(msg)
            self.say(wording)
            if wording == 'Wrong password' and row is not None and row.secured:
                self.ask_password(row)
        self._run_action(
            ssid, 'connect',
            lambda: system_settings.connect_wifi(ssid, password,
                                                 security=security or None),
            _failed)

    def disconnect(self, ssid: str) -> None:
        import system_settings
        self._run_action(ssid, 'disconnect',
                         lambda: system_settings.disconnect_wifi(ssid))

    def forget(self, ssid: str) -> None:
        import system_settings
        self._run_action(ssid, 'forget',
                         lambda: system_settings.forget_wifi(ssid))


class BluetoothPanel(_Panel):
    title = 'Bluetooth'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.powered: bool | None = None
        self.devices: list = []
        self.scanning = False
        self.show_unnamed = False
        self._scanned = False

    # ---- data

    def refresh(self) -> None:
        import system_settings

        def _load():
            return system_settings.bt_powered(), system_settings.list_bt_devices()
        self._work(_load, self._loaded)

    def _loaded(self, result) -> None:
        if result is None:
            self.say("Couldn't read Bluetooth")
            return
        powered, devices = result
        self.powered = powered
        if devices is not None:
            self.devices = list(devices)
        self.set_switch(powered)
        if powered is None:
            self.say('Bluetooth is unavailable')
        self.render()
        if powered and not self._scanned:
            self._scanned = True
            self.scan()

    def _reload_list(self) -> bool:
        import system_settings

        def _done(devices) -> None:
            if devices is not None:
                self.devices = list(devices)
                self.render()
        self._work(system_settings.list_bt_devices, _done)
        return self.scanning

    def scan(self) -> None:
        import system_settings

        self.scanning = True
        self.render()

        def _finished(_ok=None) -> None:
            if self._closed:
                return
            self.scanning = False
            self._reload_list()
        try:
            system_settings.start_bt_discovery(BT_SCAN_S, _finished)
        except Exception:
            log_exc('BluetoothPanel.scan')
            self.scanning = False
            return
        self._every(BT_POLL_MS, self._reload_list)

    def set_power(self, on: bool) -> None:
        import system_settings

        self.say('Turning Bluetooth on…' if on else 'Turning Bluetooth off…')

        def _done(ok) -> None:
            self.say('' if ok else "Couldn't switch Bluetooth")
            self._scanned = False
            self._changed()
            self.refresh()
        self._work(lambda: system_settings.set_bt_powered(on), _done)

    # ---- drawing

    def render(self) -> None:
        shade_tiles.clear(self.list)
        for kind, value in bt_entries(self.devices, bool(self.powered),
                                      self.scanning, self.show_unnamed):
            if kind == 'header':
                self.add_header(value)
            elif kind == 'note':
                self.add_note(value)
            elif kind == 'more':
                btn = shade_tiles.text_button(more_text(value), '',
                                              self._reveal_unnamed)
                self.list.append(btn)
            else:
                dev = value
                self.add_row(
                    device_glyph(dev), device_label(dev) or dev.address,
                    bt_status(dev, self._pending.get(dev.address)),
                    GLYPH_CHECK if dev.connected else '',
                    on_tap=lambda d=dev: self.tap(d),
                    on_hold=lambda d=dev: self.hold(d),
                    active=dev.connected)

    def _reveal_unnamed(self) -> None:
        self.show_unnamed = True
        self.render()

    # ---- actions

    def tap(self, dev) -> None:
        action = bt_tap(dev)
        if action == 'actions':
            self.hold(dev)
        elif action == 'connect':
            self.connect(dev)
        else:
            self.pair(dev)

    def hold(self, dev) -> None:
        actions = bt_hold_actions(dev)
        if not actions:
            self.tap(dev)
            return
        labels = {'connect': ('Connect', self.connect),
                  'disconnect': ('Disconnect', self.disconnect),
                  'rename': ('Rename', self.ask_rename),
                  'forget': ('Forget', self.forget)}
        buttons = [(labels[a][0], lambda f=labels[a][1]: f(dev))
                   for a in actions]
        buttons.append(('Cancel', self.clear_prompt))
        self.show_prompt(device_label(dev) or dev.address,
                         bt_status(dev), buttons)

    def _run_action(self, dev, op: str, job) -> None:
        self.clear_prompt()
        self._pending[dev.address] = op
        self.say('')
        self.render()

        def _done(result) -> None:
            self._pending.pop(dev.address, None)
            ok, msg = result if result else (False, '')
            if not ok and not is_harmless(msg):
                self.say(bt_error(op, msg))
            self._changed()
            self._reload_list()
        self._work(job, _done)

    def connect(self, dev) -> None:
        import system_settings
        self._run_action(dev, 'connect',
                         lambda: system_settings.connect_bt_device(dev.address))

    def disconnect(self, dev) -> None:
        import system_settings
        self._run_action(
            dev, 'disconnect',
            lambda: system_settings.disconnect_bt_device(dev.address))

    def forget(self, dev) -> None:
        import system_settings
        self._run_action(dev, 'forget',
                         lambda: system_settings.forget_bt_device(dev.address))

    def pair(self, dev) -> None:
        import system_settings
        name = device_label(dev) or dev.address

        def _ask(method, _device, detail, reply) -> None:
            if self._closed:
                reply(False)
                return
            self.ask_pairing(name, method, detail, reply)
        self._run_action(
            dev, 'pair',
            lambda: system_settings.pair_bt_device(dev.address, ask=_ask))

    def ask_pairing(self, name: str, method: str, detail: str, reply) -> None:
        """One agent question, inline in the panel."""
        prompt = pair_prompt(method, name, detail)
        if not prompt.confirm:
            self.show_prompt(prompt.title, prompt.body,
                             [('OK', self.clear_prompt)])
            return

        def _answer(ok: bool, value=None) -> None:
            self.clear_prompt()
            reply(ok, value)

        if not prompt.entry:
            self.show_prompt(prompt.title, prompt.body,
                             [('Cancel', lambda: _answer(False)),
                              ('Pair', lambda: _answer(True))])
            return
        entry = Gtk.Entry()
        _attach_osk(entry)
        entry.add_css_class('qa-panel-entry')
        if prompt.entry == 'passkey':
            try:
                entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
                entry.set_max_length(6)
            except Exception:
                log_exc('BluetoothPanel.ask_pairing: digits')
        else:
            entry.set_max_length(16)

        def _go(*_a) -> None:
            text = entry.get_text().strip()
            if not valid_pair_input(prompt.entry, text):
                self.say('That code is not valid')
                return
            _answer(True, int(text) if prompt.entry == 'passkey' else text)
        entry.connect('activate', _go)
        self.show_prompt(prompt.title, prompt.body,
                         [('Cancel', lambda: _answer(False)), ('Pair', _go)],
                         entry=entry)

    def ask_rename(self, dev) -> None:
        import system_settings

        entry = Gtk.Entry()
        _attach_osk(entry)
        entry.add_css_class('qa-panel-entry')
        entry.set_text(device_label(dev))
        entry.set_max_length(64)

        def _go(*_a) -> None:
            name = entry.get_text().strip()
            if not name:
                return
            self.clear_prompt()

            def _done(result) -> None:
                ok, msg = result if result else (False, '')
                self.say('' if ok else (msg or "Couldn't rename"))
                self._reload_list()
            self._work(lambda: system_settings.rename_bt_device(dev.address,
                                                                name), _done)
        entry.connect('activate', _go)
        self.show_prompt('Rename', '', [('Cancel', self.clear_prompt),
                                        ('Save', _go)], entry=entry)


_PANELS = {'wifi': WifiPanel, 'bt': BluetoothPanel}


def has_panel(key: str) -> bool:
    return key in _PANELS


def make_panel(key: str, on_back=None, on_open_settings=None, spawn=None,
               post=None, on_changed=None):
    """The detail panel for tile ``key``, or None when it has none (the
    chevron then opens Settings)."""
    cls = _PANELS.get(key)
    if cls is None:
        return None
    if spawn is None:
        import threading

        def spawn(target):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            return thread
    if post is None:
        def post(callback, *args):
            GLib.idle_add(callback, *args)
    return cls(on_back, on_open_settings, spawn, post, on_changed)
