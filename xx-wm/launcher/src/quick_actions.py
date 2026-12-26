# SPDX-License-Identifier: MPL-2.0
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import NamedTuple, Callable

import gi

gi.require_version('Gtk', '4.0')

from gi.repository import Gdk, GLib, Gio, Gtk
from als_brightness import ALSBrightness, apply_backlight_pct
import backlight
from config import ShellConfig, ThemePreset
import shade_model
import shade_tiles
from shell_log import log_exc


def _spawn_worker_thread(target: Callable[[], None]):
    """Run target off the GTK main thread; never raises.

    Slow D-Bus probes and subprocess reads belong here. Results must come
    back via _post_to_main — GTK widgets stay on the main thread.
    """
    try:
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread
    except Exception:
        try:
            target()
        except Exception:
            log_exc('quick_actions._spawn_worker_thread: target')
        return None


def _post_to_main(callback: Callable, *args):
    """Deliver callback results to the GTK main thread.

    Falls back to a direct call when GLib.idle_add is unavailable, which
    only happens under the headless test seams.
    """
    idle_add = getattr(GLib, 'idle_add', None)
    if idle_add is None:
        return callback(*args)
    try:
        idle_add(callback, *args)
    except Exception:
        log_exc('quick_actions._post_to_main: idle_add')


_NM_PATH = '/org/freedesktop/NetworkManager'
_NM_IFACE = 'org.freedesktop.NetworkManager'
_BLUEZ_ADAPTER_PATH = '/org/bluez/hci0'
_BLUEZ_ADAPTER_IFACE = 'org.bluez.Adapter1'
_PROPS_IFACE = 'org.freedesktop.DBus.Properties'


def theme_css(preset: ThemePreset) -> str:
    # Tiles render through the shared glyph-tile builder (common/xx_ui),
    # so this sheet only owns the panel chrome the design system has no
    # component for: the two slider rows. They sit flat on the sheet,
    # glyph, 2 px track with a 4x20 thumb, tabular readout; colors are
    # the brand opacity ramp of the preset foreground (16% track,
    # 80% glyph) so every preset gets the same hierarchy as AMOLED.
    fg = preset.foreground
    return f"""
.qa-panel {{
    background: transparent;
    color: {fg};
}}
.qa-sep {{
    min-height: 0;
    margin: 0;
    background: none;
}}
.qa-sliders {{
    margin-top: 4px;
    padding: 0;
    background: none;
    border: none;
}}
.qa-row {{
    min-height: 44px;
    padding: 0;
}}
.qa-row-glyph {{
    color: alpha({fg}, 0.80);
    -gtk-icon-size: 20px;
    min-width: 20px;
}}
.qa-readout {{
    font-size: 12px;
    font-feature-settings: "tnum";
    color: {preset.muted};
    min-width: 28px;
}}
.qa-slider-label {{
    font-size: 10px;
    letter-spacing: 0.16em;
    color: {preset.muted};
}}
.qa-row-btn {{
    font-size: 10px;
    letter-spacing: 0.12em;
    min-height: 28px;
    padding: 0 10px;
    border-radius: 3px;
    background: none;
    box-shadow: none;
    border: 1px solid alpha({fg}, 0.16);
    color: alpha({fg}, 0.80);
}}
.qa-row-btn:active {{
    background: {preset.surface_alt};
}}
.qa-row-btn:checked {{
    background: {fg};
    color: {preset.background};
    border-color: {fg};
}}
.shade-slider {{
    padding: 0;
    margin: 0;
    min-height: 44px;
}}
.shade-slider trough {{
    background: alpha({fg}, 0.16);
    min-height: 2px;
    border-radius: 1px;
    margin: 0 2px;
    outline: none;
}}
.shade-slider highlight {{
    background: {fg};
    min-height: 2px;
    border-radius: 1px;
}}
.shade-slider slider {{
    background: {fg};
    border: none;
    box-shadow: none;
    outline: none;
    border-radius: 2px;
    min-width: 4px;
    min-height: 20px;
    margin: -9px -2px;
}}
.shade-slider:disabled highlight,
.shade-slider:disabled slider {{
    background: alpha({fg}, 0.25);
}}
""" + shade_tiles.theme_css(preset)


_ICON_DIR = Path(__file__).with_name('icons')

# Tile keys whose glyph file carries another name.
_TILE_GLYPHS = {'tailscale': 'tailnet', 'auto_br': 'auto-br'}


def tile_icon_name(key: str) -> str:
    """Symbolic icon a tile draws (installed next to this module)."""
    return f'xx-shade-{_TILE_GLYPHS.get(key, key)}-symbolic'


def ensure_shade_icons(display=None) -> None:
    """Put the shade glyph directory on the display's icon-theme search
    path (once). Symbolic icons recolor with the theme via CSS color."""
    try:
        display = display if display is not None else Gdk.Display.get_default()
        if display is None:
            return
        icon_theme = Gtk.IconTheme.get_for_display(display)
        path = str(_ICON_DIR)
        if path not in list(icon_theme.get_search_path() or []):
            icon_theme.add_search_path(path)
    except Exception:
        log_exc('quick_actions.ensure_shade_icons: Display.get_default')


# --- DBus helpers (best-effort, all failures are silent) ---

def _dbus_system() -> Gio.DBusConnection | None:
    try:
        return Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    except GLib.Error:
        return None


def _nm_get(prop: str) -> bool | None:
    bus = _dbus_system()
    if not bus:
        return None
    try:
        result = bus.call_sync(
            'org.freedesktop.NetworkManager',
            '/org/freedesktop/NetworkManager',
            'org.freedesktop.DBus.Properties', 'Get',
            GLib.Variant('(ss)', ('org.freedesktop.NetworkManager', prop)),
            GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE, 800, None,
        )
        return bool(result.unpack()[0])
    except GLib.Error:
        return None


def _nm_set(prop: str, value: bool) -> None:
    bus = _dbus_system()
    if not bus:
        return
    try:
        bus.call_sync(
            'org.freedesktop.NetworkManager',
            '/org/freedesktop/NetworkManager',
            'org.freedesktop.DBus.Properties', 'Set',
            GLib.Variant('(ssv)', ('org.freedesktop.NetworkManager', prop, GLib.Variant('b', value))),
            None, Gio.DBusCallFlags.NONE, 800, None,
        )
    except GLib.Error:
        pass


_NM_DEV_WIFI = 2  # NetworkManager DeviceType


def _nm_has_wifi_device() -> bool:
    """False also covers NM being down, so the Hotspot tile hides entirely."""
    bus = _dbus_system()
    if not bus:
        return False
    try:
        devices = bus.call_sync(
            'org.freedesktop.NetworkManager',
            '/org/freedesktop/NetworkManager',
            'org.freedesktop.DBus.Properties', 'Get',
            GLib.Variant('(ss)', ('org.freedesktop.NetworkManager', 'Devices')),
            GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE, 800, None,
        ).unpack()[0]
        for dev_path in devices:
            dtype = bus.call_sync(
                'org.freedesktop.NetworkManager', dev_path,
                'org.freedesktop.DBus.Properties', 'Get',
                GLib.Variant('(ss)',
                             ('org.freedesktop.NetworkManager.Device',
                              'DeviceType')),
                GLib.VariantType('(v)'),
                Gio.DBusCallFlags.NONE, 800, None,
            ).unpack()[0]
            if int(dtype) == _NM_DEV_WIFI:
                return True
    except GLib.Error:
        return False
    return False


_NM_DEV_MODEM = 8  # NetworkManager DeviceType


def _nm_device_types() -> set[int] | None:
    """DeviceType of every NetworkManager device; None when NM is not
    reachable (then nothing is called missing). Worker thread only."""
    bus = _dbus_system()
    if not bus:
        return None
    try:
        devices = bus.call_sync(
            'org.freedesktop.NetworkManager',
            '/org/freedesktop/NetworkManager',
            'org.freedesktop.DBus.Properties', 'Get',
            GLib.Variant('(ss)', ('org.freedesktop.NetworkManager', 'Devices')),
            GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE, 800, None,
        ).unpack()[0]
        types: set[int] = set()
        for dev_path in devices:
            types.add(int(bus.call_sync(
                'org.freedesktop.NetworkManager', dev_path,
                'org.freedesktop.DBus.Properties', 'Get',
                GLib.Variant('(ss)',
                             ('org.freedesktop.NetworkManager.Device',
                              'DeviceType')),
                GLib.VariantType('(v)'),
                Gio.DBusCallFlags.NONE, 800, None,
            ).unpack()[0]))
        return types
    except Exception:
        return None


def radio_presence(device_types: set[int] | None,
                   bt_powered: bool | None) -> dict[str, str]:
    """Tiles whose radio is missing, with the line the greyed tile shows:
    Mobile data without a modem ("No modem"), Wi-Fi without a Wi-Fi
    device, Bluetooth without an adapter, Airplane with none of them.
    Unknown (NM down) calls nothing missing."""
    out: dict[str, str] = {}
    if device_types is not None:
        if _NM_DEV_MODEM not in device_types:
            out['data'] = shade_model.UNAVAILABLE['data']
        if _NM_DEV_WIFI not in device_types:
            out['wifi'] = shade_model.UNAVAILABLE['wifi']
    if bt_powered is None:
        out['bt'] = shade_model.UNAVAILABLE['bt']
    if {'data', 'wifi', 'bt'} <= set(out):
        out['airplane'] = shade_model.UNAVAILABLE['airplane']
    return out


def _query_presence() -> dict[str, str]:
    """radio_presence() from live D-Bus reads; worker thread only."""
    try:
        types = _nm_device_types()
    except Exception:
        types = None
    try:
        bt = _bluez_get()
    except Exception:
        bt = None
    return radio_presence(types, bt)


def _bluez_get() -> bool | None:
    bus = _dbus_system()
    if not bus:
        return None
    try:
        result = bus.call_sync(
            'org.bluez', '/org/bluez/hci0',
            'org.freedesktop.DBus.Properties', 'Get',
            GLib.Variant('(ss)', ('org.bluez.Adapter1', 'Powered')),
            GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE, 800, None,
        )
        return bool(result.unpack()[0])
    except GLib.Error:
        return None


def _bluez_set(value: bool) -> None:
    bus = _dbus_system()
    if not bus:
        return
    try:
        bus.call_sync(
            'org.bluez', '/org/bluez/hci0',
            'org.freedesktop.DBus.Properties', 'Set',
            GLib.Variant('(ssv)', ('org.bluez.Adapter1', 'Powered', GLib.Variant('b', value))),
            None, Gio.DBusCallFlags.NONE, 800, None,
        )
    except GLib.Error:
        pass


def _toggle_airplane(enabled: bool) -> None:
    _nm_set('WirelessEnabled', not enabled)
    _nm_set('WwanEnabled', not enabled)
    _bluez_set(not enabled)


def _get_airplane_state() -> bool | None:
    """Airplane reads back ON only while both radios report disabled.

    Either property unknown (service down) means unknown — never a guess.
    Runs on a worker thread; callers must not invoke it on the main loop.
    """
    wifi = _nm_get('WirelessEnabled')
    wwan = _nm_get('WwanEnabled')
    if wifi is None or wwan is None:
        return None
    return (not wifi) and (not wwan)


def format_tile_state(key: str, active: bool, detail: str | None = None) -> str:
    """Second-line text under a tile title: the connected SSID / BT device
    while on ("Not connected" without one), Tailnet's sign-in state, plain
    On/Off otherwise (shade_model.state_line)."""
    return shade_model.state_line(key, bool(active), detail or '')


_SIGN_IN_TEXT = 'Sign in'  # tailscale.SIGN_IN, kept import-free here


def tile_needs_attention(key: str, active: bool,
                         detail: str | None = None) -> bool:
    """True while a tile wants the user (dot + text-weight state line):
    today only a Tailnet that needs a browser sign-in."""
    return key == 'tailscale' and not active and detail == _SIGN_IN_TEXT


_TILE_SETTINGS_SECTIONS = {
    'wifi': 'wifi',
    'bt': 'bluetooth',
    'data': 'mobile',
    'airplane': 'mobile',
    'night': 'display',
    'tailscale': 'services',
    'nope': 'nope',
    # Caffeine's auto-off sits with Automatic suspend on the Battery page.
    'caffeine': 'standby',
}


def tile_settings_section(key: str) -> str | None:
    """Settings page section a tile long-press opens (None = top of page)."""
    return _TILE_SETTINGS_SECTIONS.get(key)


# State line a tile shows before the first async probe lands.
_TILE_NEUTRAL_TEXT = '…'


def _has_backlight() -> bool:
    """True when the screen has a backlight node; without one the
    brightness row would be a dead slider, so the panel hides it. Halium
    panels (FLX1) are LED-class (leds/lcd-backlight), not backlight-class:
    checking only /sys/class/backlight hid the slider there."""
    try:
        return backlight.find() is not None
    except OSError:
        return False


def _get_wifi_ssid() -> str | None:
    """Connected SSID without triggering a scan (--rescan no); None when
    offline or nmcli is absent. Worker thread only: it spawns a process."""
    import shutil
    if shutil.which('nmcli') is None:
        return None
    from system_status import wifi_ssid
    try:
        result = wifi_ssid()
    except Exception:
        return None
    result = (result or '').strip()
    return result or None


def _variant_text(value: object) -> object:
    unpack = getattr(value, 'unpack', None)
    if callable(unpack):
        try:
            return unpack()
        except Exception:
            return value
    return value


def _get_bt_device_name() -> str | None:
    """Name of a Connected BlueZ device via ObjectManager; None when none.
    Worker thread only: synchronous D-Bus with a short timeout."""
    bus = _dbus_system()
    if bus is None:
        return None
    try:
        objects = bus.call_sync(
            'org.bluez', '/',
            'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects',
            None,
            GLib.VariantType('(a{oa{sa{sv}}})'),
            Gio.DBusCallFlags.NONE, 800, None,
        ).unpack()[0]
    except Exception:
        return None
    if not isinstance(objects, dict):
        return None
    for interfaces in objects.values():
        if not isinstance(interfaces, dict):
            continue
        props = interfaces.get('org.bluez.Device1')
        if not isinstance(props, dict):
            continue
        if not bool(_variant_text(props.get('Connected', False))):
            continue
        for prop in ('Name', 'Alias'):
            name = _variant_text(props.get(prop, ''))
            if isinstance(name, str) and name:
                return name
        address = _variant_text(props.get('Address', ''))
        if isinstance(address, str) and address:
            return address
    return None


def _query_tile_details() -> dict[str, str]:
    """Per-tile detail strings (SSID / BT name); best-effort, worker only."""
    details: dict[str, str] = {}
    try:
        ssid = _get_wifi_ssid()
    except Exception:
        ssid = None
    if ssid:
        details['wifi'] = ssid
    try:
        name = _get_bt_device_name()
    except Exception:
        name = None
    if name:
        details['bt'] = name
    if _TS_LAST is not None:
        details['tailscale'] = _TS_LAST.detail
    return details


def _torch_leds() -> list[Path]:
    return sorted((backlight.sysfs_class() / 'leds').glob('*torch*'))


def _toggle_torch(enabled: bool) -> None:
    for led in _torch_leds():
        bright = led / 'brightness'
        max_p = led / 'max_brightness'
        try:
            max_val = int(max_p.read_text()) if max_p.exists() else 1
            bright.write_text(str(max_val if enabled else 0))
        except OSError:
            pass


def _get_torch_state() -> bool | None:
    leds = _torch_leds()
    if not leds:
        return None
    try:
        return any(int((led / 'brightness').read_text().strip() or 0) > 0
                   for led in leds)
    except (OSError, ValueError):
        return None


_NM_ACTIVE_TYPE_AP = 'ap'  # ActiveConnection.Type while a hotspot is up


def _active_hotspot_path(bus: Gio.DBusConnection) -> str | None:
    """Resolve the active hotspot by NM's Type='ap', never by profile name:
    the profile behind it may be renamed or auto-created. Raises GLib.Error
    when NM is unreachable."""
    conns = bus.call_sync(
        'org.freedesktop.NetworkManager',
        '/org/freedesktop/NetworkManager',
        'org.freedesktop.DBus.Properties', 'Get',
        GLib.Variant('(ss)', ('org.freedesktop.NetworkManager',
                              'ActiveConnections')),
        GLib.VariantType('(v)'),
        Gio.DBusCallFlags.NONE, 800, None,
    ).unpack()[0]
    for path in conns:
        actype = bus.call_sync(
            'org.freedesktop.NetworkManager', path,
            'org.freedesktop.DBus.Properties', 'Get',
            GLib.Variant('(ss)',
                         ('org.freedesktop.NetworkManager.Connection.Active',
                          'Type')),
            GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE, 800, None,
        ).unpack()[0]
        if actype == _NM_ACTIVE_TYPE_AP:
            return path
    return None


def _toggle_hotspot(enabled: bool) -> None:
    if enabled:
        try:
            subprocess.Popen(['nmcli', 'device', 'wifi', 'hotspot'],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True)
        except OSError:
            pass
        return
    bus = _dbus_system()
    if bus is None:
        return
    try:
        active = _active_hotspot_path(bus)
    except GLib.Error:
        return
    if active is None:
        return
    try:
        bus.call_sync(
            'org.freedesktop.NetworkManager',
            '/org/freedesktop/NetworkManager',
            'org.freedesktop.NetworkManager', 'DeactivateConnection',
            GLib.Variant('(o)', (active,)), None,
            Gio.DBusCallFlags.NONE, 800, None,
        )
    except GLib.Error:
        pass


def _get_hotspot_state() -> bool | None:
    bus = _dbus_system()
    if bus is None:
        return None
    try:
        return _active_hotspot_path(bus) is not None
    except GLib.Error:
        return None


# --- Location (GeoClue2 master switch) ---

# GeoClue2 has no enable/disable control on its Manager; clients negotiate
# with a registered authorization agent (the same lever GNOME Shell and phosh
# pull). This tile is a global master switch, not per-app policy: while ON
# every client is granted up to EXACT accuracy, while OFF MaxAccuracyLevel=0
# denies all clients (and revokes live ones).
_GEOCLUE_NAME = 'org.freedesktop.GeoClue2'
_GEOCLUE_MGR_PATH = '/org/freedesktop/GeoClue2/Manager'
_GEOCLUE_MGR_IFACE = 'org.freedesktop.GeoClue2.Manager'
_GEOCLUE_CLIENT_IFACE = 'org.freedesktop.GeoClue2.Client'
_AGENT_IFACE = 'org.freedesktop.GeoClue2.Agent'
_AGENT_PATH = '/org/xxwm/GeoClueAgent'
_AGENT_XML = (
    '<node>'
    f'<interface name="{_AGENT_IFACE}">'
    '<method name="AuthorizeApp">'
    '<arg type="s" direction="in" name="app_id"/>'
    '<arg type="u" direction="in" name="req_accuracy"/>'
    '<arg type="u" direction="out" name="allowed_accuracy"/>'
    '</method>'
    '<property name="MaxAccuracyLevel" type="u" access="read"/>'
    '</interface>'
    '</node>'
)

# GClueAccuracyLevel: NONE=0 … EXACT=8
_ACC_EXACT = 8


def max_accuracy_changed_params(level: int, glib=None):
    """``(sa{sv}as)`` PropertiesChanged body for MaxAccuracyLevel, built in
    one step with a plain dict (never nest a prebuilt container Variant)."""
    glib = glib if glib is not None else GLib
    return glib.Variant('(sa{sv}as)', (
        _AGENT_IFACE,
        {'MaxAccuracyLevel': glib.Variant('u', int(level))},
        [],
    ))


class LocationState:
    """GeoClue2 toggle without root.

    Geoclue serves ONE agent system-wide, so registration is lazy (first
    enable) and the slot is released on disable; if another agent owns the
    slot (e.g. phosh's prompting agent) the tile hides. The daemon's name
    owner is watched so state stays honest across geoclue restarts.
    """

    def __init__(self, on_change: Callable[[], None] | None = None) -> None:
        self.enabled = False
        self.on_change = on_change
        self._obj_id: int | None = None
        self._owner: str | None = None
        self._rejected = False
        try:
            Gio.bus_watch_name(
                Gio.BusType.SYSTEM, _GEOCLUE_NAME,
                Gio.BusNameWatcherFlags.NONE,
                self._on_owner_appeared, self._on_owner_vanished)
        except Exception:
            log_exc('quick_actions.__init__: Gio.bus_watch_name')

    def active_clients(self, bus=None) -> list[str]:
        """Desktop ids with a live location fix (clients that called Start
        and are still active). Worker thread only; [] when geoclue is
        unreachable. The privacy monitor consumes this instead of running
        its own agent — geoclue serves one agent system-wide."""
        if bus is None:
            bus = _dbus_system()
        if bus is None:
            return []
        try:
            # Polled by the privacy monitor: never start geoclue for it.
            paths = bus.call_sync(
                _GEOCLUE_NAME, _GEOCLUE_MGR_PATH, _GEOCLUE_MGR_IFACE,
                'GetClients', None,
                GLib.VariantType('(ao)'),
                Gio.DBusCallFlags.NO_AUTO_START, 1500, None,
            ).unpack()[0]
        except Exception:
            return []
        users: list[str] = []
        for path in paths or ():
            try:
                props = bus.call_sync(
                    _GEOCLUE_NAME, str(path),
                    'org.freedesktop.DBus.Properties', 'GetAll',
                    GLib.Variant('(s)', (_GEOCLUE_CLIENT_IFACE,)),
                    GLib.VariantType('(a{sv})'),
                    Gio.DBusCallFlags.NO_AUTO_START, 1500, None,
                ).unpack()[0]
            except Exception:
                continue
            if not isinstance(props, dict):
                continue
            if not bool(_variant_text(props.get('Active', False))):
                continue
            desktop = _variant_text(props.get('DesktopId', ''))
            label = str(desktop).strip() if desktop else ''
            if label and label not in users:
                users.append(label)
        return users

    def available(self) -> bool:
        """Read-only probe: daemon reachable and no live rejection. Never
        registers — claiming the system's single agent slot must wait for an
        explicit enable."""
        if self._rejected:
            return False
        bus = _dbus_system()
        if bus is None:
            return False
        try:
            bus.call_sync(
                _GEOCLUE_NAME, _GEOCLUE_MGR_PATH,
                'org.freedesktop.DBus.Properties', 'Get',
                GLib.Variant('(ss)', (_GEOCLUE_NAME + '.Manager', 'InUse')),
                GLib.VariantType('(v)'),
                Gio.DBusCallFlags.NONE, 800, None,
            )
        except GLib.Error:
            return False
        return True

    def is_active(self) -> bool:
        # Honest ON requires a live registration with the current owner.
        return self.enabled and self._obj_id is not None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        bus = _dbus_system()
        if bus is None:
            return
        if self.enabled:
            self._activate(bus)
        else:
            self._deactivate(bus)

    def _activate(self, bus: Gio.DBusConnection) -> None:
        if self._obj_id is not None:
            self._rejected = False
            self._notify_max_accuracy(bus)
            self._fire_change()
            return
        if not self._register(bus):
            self._reject()
        self._fire_change()

    def _reject(self) -> None:
        self.enabled = False
        self._rejected = True

    def _deactivate(self, bus: Gio.DBusConnection) -> None:
        # Revoke before releasing the slot so the daemon sees MaxAccuracyLevel=0.
        self._notify_max_accuracy(bus)
        self._unregister(bus)
        self._fire_change()

    def _fire_change(self) -> None:
        if self.on_change is None:
            return
        try:
            self.on_change()
        except Exception:
            log_exc('quick_actions._fire_change: on_change')

    def _register(self, bus: Gio.DBusConnection) -> bool:
        """Export the agent and ask geoclue for the slot without waiting:
        the tile shows ON at once and a refusal turns it back off (and
        hides it) when the reply lands. False when the export failed."""
        if self._obj_id is not None:
            return True
        try:
            info = Gio.DBusNodeInfo.new_for_xml(_AGENT_XML)
            obj_id = bus.register_object(
                _AGENT_PATH, info.interfaces[0],
                self._on_method_call, self._on_get_property, None)
        except Exception:
            return False
        self._obj_id = obj_id

        def _done(conn, result) -> None:
            try:
                conn.call_finish(result)
            except Exception:
                if self._obj_id == obj_id:
                    self._drop_export(conn)
                    self._reject()
                    self._fire_change()
                return
            if self._obj_id == obj_id:
                self._rejected = False
                self._notify_max_accuracy(conn)
                self._fire_change()

        try:
            bus.call(
                _GEOCLUE_NAME, _GEOCLUE_MGR_PATH,
                _GEOCLUE_NAME + '.Manager', 'RegisterAgent',
                GLib.Variant('(o)', (_AGENT_PATH,)), None,
                Gio.DBusCallFlags.NONE, 2000, None, _done,
            )
        except Exception:
            self._drop_export(bus)
            return False
        return True

    def _unregister(self, bus: Gio.DBusConnection) -> None:
        if self._obj_id is None:
            return

        def _done(conn, result) -> None:
            try:
                conn.call_finish(result)
            except Exception:
                log_exc('quick_actions._done: conn.call_finish')

        try:
            bus.call(
                _GEOCLUE_NAME, _GEOCLUE_MGR_PATH,
                _GEOCLUE_NAME + '.Manager', 'UnregisterAgent',
                GLib.Variant('(o)', (_AGENT_PATH,)), None,
                Gio.DBusCallFlags.NONE, 2000, None, _done,
            )
        except Exception:
            log_exc('quick_actions._unregister: bus.call')
        self._drop_export(bus)

    def _drop_export(self, bus: Gio.DBusConnection | None) -> None:
        if self._obj_id is None:
            return
        if bus is not None:
            try:
                bus.unregister_object(self._obj_id)
            except Exception:
                pass
        self._obj_id = None

    def _on_owner_appeared(self, _conn, _name, owner: str) -> None:
        if owner == self._owner:
            return
        # A new owner means the old daemon (and our registration with it)
        # died, even when no vanish was observed first.
        self._drop_export(_dbus_system())
        self._owner = owner
        self._rejected = False
        if self.enabled:
            bus = _dbus_system()
            if bus is not None:
                self._activate(bus)
                return
        self._fire_change()

    def _on_owner_vanished(self, _conn, _name) -> None:
        if self._owner is None:
            return
        self._owner = None
        was_registered = self._obj_id is not None
        self._drop_export(_dbus_system())
        if was_registered:
            self._fire_change()

    def _max_accuracy(self) -> int:
        return _ACC_EXACT if self.enabled else 0

    def _allow(self, req_accuracy: int) -> int:
        return min(int(req_accuracy), _ACC_EXACT) if self.enabled else 0

    def _notify_max_accuracy(self, bus: Gio.DBusConnection) -> None:
        if self._obj_id is None:
            return
        try:
            bus.emit_signal(
                None, _AGENT_PATH, 'org.freedesktop.DBus.Properties',
                'PropertiesChanged',
                max_accuracy_changed_params(self._max_accuracy()),
            )
        except Exception:
            log_exc('quick_actions._notify_max_accuracy: bus.emit_signal')

    def _on_method_call(self, _conn, _sender, _path, _iface, method,
                        params, invocation) -> None:
        if method == 'AuthorizeApp':
            req = params.unpack()[1]
            invocation.return_value(GLib.Variant('(u)', (self._allow(req),)))
            return
        invocation.return_error_by_name(
            'org.freedesktop.DBus.Error.UnknownMethod')

    def _on_get_property(self, _conn, _sender, _path, _iface, prop):
        if prop == 'MaxAccuracyLevel':
            return GLib.Variant('u', self._max_accuracy())
        return None


_SLIDER_DEFAULT_PCT = 50
_SLIDER_APPLY_DEBOUNCE_MS = 200
# A live read never moves a slider the finger moved this recently.
_SLIDER_TOUCH_HOLD_SECS = 1.5

# Tiles whose setter is a system D-Bus write or a sysfs write: they run on
# a worker and the tile shows what the system reads back afterwards.
_WORKER_TOGGLE_KEYS = frozenset({'wifi', 'bt', 'data', 'airplane', 'hotspot',
                                 'torch'})
# In-process toggles that can refuse: paint the state read back at once.
_READBACK_TOGGLE_KEYS = frozenset({'saver', 'caffeine'})


def _read_sysfs_brightness_pct(
    backlight_root: Path | None = None,
) -> int | None:
    """Brightness percent from kernel backlight sysfs nodes (unprivileged
    instant reads, the same nodes brightnessctl reports); None when no
    node parses."""
    if backlight_root is None:
        backlight_root = backlight.sysfs_class() / 'backlight'
    for path in backlight_root.glob('*/brightness'):
        try:
            current = int(path.read_text())
            max_val = int((path.parent / 'max_brightness').read_text())
            if max_val:
                return backlight.raw_to_pct(current, max_val)
        except (OSError, ValueError):
            pass
    return None


def _get_brightness_pct() -> int:
    pct = _read_sysfs_brightness_pct()
    if pct is None:
        pct = backlight.read_pct()  # LED-class panels (Halium)
    return _SLIDER_DEFAULT_PCT if pct is None else pct


def _set_brightness_pct(pct: int) -> None:
    # No panel backlight (a workstation, the snapshot rig): write nothing.
    # A bare brightnessctl would set the first LED it finds.
    cmd = backlight.brightnessctl_args()
    if cmd is None:
        return
    level = f'{max(1, pct)}%'
    maximum = backlight.read_max()
    if maximum and backlight.usable_range(maximum) != (1, maximum):
        level = str(backlight.pct_to_raw(pct, maximum))
    try:
        subprocess.Popen(cmd + ['set', level], close_fds=True)
        return
    except FileNotFoundError:
        pass
    # brightnessctl is absent: logind's Session.SetBrightness next, sysfs
    # only as a last resort (direct writes fail with EACCES as the user).
    apply_backlight_pct(pct)


def _get_volume_pct() -> int:
    try:
        out = subprocess.check_output(
            ['pactl', 'get-sink-volume', '@DEFAULT_SINK@'],
            text=True, timeout=1,
        )
        for token in out.split():
            if token.endswith('%'):
                return int(token.rstrip('%'))
    except Exception:
        log_exc('quick_actions._get_volume_pct: subprocess.check_output')
    return _SLIDER_DEFAULT_PCT


def _set_volume_pct(pct: int) -> None:
    try:
        subprocess.Popen(['pactl', 'set-sink-volume', '@DEFAULT_SINK@', f'{pct}%'], close_fds=True)
    except FileNotFoundError:
        pass


def parse_sink_mute(text: str) -> bool | None:
    """'Mute: yes' / 'Mute: no' from pactl get-sink-mute; None otherwise."""
    for line in (text or '').splitlines():
        head, _, value = line.partition(':')
        if head.strip().lower() == 'mute':
            value = value.strip().lower()
            if value in ('yes', 'no'):
                return value == 'yes'
    return None


def _toggle_sink_mute() -> bool | None:
    """Flip the default sink's mute (worker only); the state read back."""
    try:
        subprocess.run(['pactl', 'set-sink-mute', '@DEFAULT_SINK@', 'toggle'],
                       timeout=2, check=False, close_fds=True)
        out = subprocess.check_output(
            ['pactl', 'get-sink-mute', '@DEFAULT_SINK@'], text=True, timeout=1)
    except Exception:
        log_exc('quick_actions._toggle_sink_mute: pactl')
        return None
    return parse_sink_mute(out)


def _hint_label(text: str):
    """A muted wrapped line inside the sheet (edit-mode hints)."""
    lbl = Gtk.Label(label=text, xalign=0, wrap=True)
    lbl.add_css_class('qa-edit-hint')
    return lbl


def _read_slider_values() -> tuple[int, int]:
    """One getter batch per expand: (brightness_pct, volume_pct)."""
    return _get_brightness_pct(), _get_volume_pct()


# --- Tile definitions ---

class _TileDef(NamedTuple):
    key: str
    label: str
    get_state: Callable[[], bool | None]
    set_state: Callable[[bool], None]
    tier: int  # 1 = always shown, 2 = expanded only


def _recorder_available() -> bool:
    """True when wf-recorder is installed; without it the Record tile
    hides entirely instead of offering a fake fallback."""
    try:
        import capture
        return bool(capture.recorder_available())
    except Exception:
        return False


def _get_record_state() -> bool | None:
    try:
        import capture
        return bool(capture.get_recorder().is_recording())
    except Exception:
        return None


def _set_record_state(value: bool) -> None:
    try:
        import capture
        capture.get_recorder().set_recording(bool(value))
    except Exception:
        log_exc('_set_record_state: get_recorder().set_recording')


def _night_light_available() -> bool:
    """True when wlsunset or gammastep is installed; without either the
    Night tile hides entirely instead of offering a dead toggle."""
    import shutil
    try:
        return shutil.which('wlsunset') is not None or \
            shutil.which('gammastep') is not None
    except Exception:
        return False


def _display_module():
    import settings_display
    return settings_display


def _get_night_state() -> bool | None:
    try:
        return _display_module().tile_get_night()
    except Exception:
        return None


def _set_night_state(value: bool) -> None:
    try:
        _display_module().tile_set_night(bool(value))
    except Exception:
        log_exc('_set_night_state: _display_module().tile_set_night')


def _tailscale_available() -> bool:
    """True when the tailscale CLI is installed; without it the tile hides."""
    try:
        import tailscale
        return tailscale.available()
    except Exception:
        return False


def _captions_installed() -> bool:
    """True when xx-captions is installed; without it the Captions tile
    hides entirely instead of offering a dead toggle."""
    try:
        import captions
        return bool(captions.captions_installed())
    except Exception:
        return False


def _captions_controller(panel: object) -> object | None:
    return getattr(panel, '_captions', None)


def _get_captions_state(panel: object) -> bool | None:
    ctrl = _captions_controller(panel)
    if ctrl is None:
        return None
    try:
        return bool(ctrl.active)
    except Exception:
        return None


def _set_captions_state(panel: object, value: bool) -> None:
    ctrl = _captions_controller(panel)
    if ctrl is None:
        return
    try:
        ctrl.set_enabled(bool(value))
    except Exception:
        log_exc('quick_actions._set_captions_state: ctrl.set_enabled')


def _make_captions_controller(on_change) -> object | None:
    try:
        import captions
        return captions.CaptionsController(on_change=on_change)
    except Exception:
        return None


def _open_captions_overlay() -> None:
    try:
        import captions
        captions.open_overlay()
    except Exception:
        log_exc('quick_actions._open_captions_overlay: captions.open_overlay')


# Last Tailscale status read by the tile-state worker; the detail query in
# the same refresh reuses it instead of running the CLI twice.
_TS_LAST = None


def _get_tailscale_state() -> bool | None:
    global _TS_LAST
    import tailscale
    _TS_LAST = tailscale.status()
    if _TS_LAST.state == tailscale.UNAVAILABLE:
        return None
    return _TS_LAST.state == tailscale.RUNNING


def _get_saver_state() -> bool | None:
    """Battery-saver tile state: the standby controller's effective saver
    (manual toggle or automatic low-battery). Reached through the
    process-wide registry so the tile list needs no panel wiring."""
    try:
        from app_standby import get_standby
        return bool(get_standby().saver_effective)
    except Exception:
        return None


def _set_saver_state(value: bool) -> None:
    try:
        from app_standby import get_standby
        get_standby().set_saver(bool(value))
    except Exception:
        log_exc('quick_actions._set_saver_state: get_standby().set_saver')


def _get_caffeine_state() -> bool | None:
    """Caffeine (keep the screen on): the shared idle-inhibit hub's
    'caffeine' reason. Pure in-process state, never a bus call."""
    try:
        from idle_inhibit import get_hub
        return bool(get_hub().caffeine_active())
    except Exception:
        return None


def _set_caffeine_state(value: bool, config: object = None) -> None:
    """Toggle Caffeine; on, it ends itself after `caffeine_minutes`
    (default 60, 0 = until off), on lock, and when the screen goes off."""
    try:
        from idle_inhibit import caffeine_minutes, get_hub
        get_hub().set_caffeine(bool(value), caffeine_minutes(config))
    except Exception:
        log_exc('quick_actions._set_caffeine_state: get_hub().set_caffeine')


# Two wide columns on every page and in the collapsed row.
_TILE_COLUMNS = 2
# Tiles the shell drives (it passes the backing object in): without it
# the tile has nothing to show, so it leaves the sheet rather than greying.
_STATE_TILES = frozenset({'dnd', 'focus', 'nope'})


_TILES: list[_TileDef] = [
    _TileDef('wifi',     'WiFi',     lambda: _nm_get('WirelessEnabled'), lambda v: _nm_set('WirelessEnabled', v), 1),
    _TileDef('bt',       'BT',       _bluez_get,                          _bluez_set,                              1),
    _TileDef('data',     'Data',     lambda: _nm_get('WwanEnabled'),      lambda v: _nm_set('WwanEnabled', v),     1),
    _TileDef('airplane', 'Airplane', _get_airplane_state,                _toggle_airplane,                        1),
    _TileDef('torch',    'Torch',    _get_torch_state,                    _toggle_torch,                           2),
    _TileDef('dnd',      'DnD',      lambda: None,                        lambda _v: None,                         2),
    _TileDef('focus',    'Focus',    lambda: None,                        lambda _v: None,                         2),
    _TileDef('nope',     'Nope',     lambda: None,                        lambda _v: None,                         2),
    _TileDef('saver',    'Saver',    _get_saver_state,                    _set_saver_state,                        2),
    _TileDef('caffeine', 'Caffeine', _get_caffeine_state,                 _set_caffeine_state,                     2),
    _TileDef('record',   'Record',   _get_record_state,                   _set_record_state,                     2),
    _TileDef('captions', 'Captions', lambda: None,                        lambda _v: None,                         2),
    _TileDef('auto_br',  'Auto',     lambda: None,                        lambda _v: None,                         2),
    _TileDef('location', 'Location', lambda: None,                        lambda _v: None,                         2),
    _TileDef('hotspot',  'Hotspot',  _get_hotspot_state,                  _toggle_hotspot,                         2),
    _TileDef('night',    'Night',    _get_night_state,                    _set_night_state,                        2),
    _TileDef('tailscale', 'Tailnet',  _get_tailscale_state,               lambda _v: None,                         2),
]


class QuickActionsPanel(Gtk.Box):
    """
    Quick-actions tile grid + brightness/volume sliders.
    Embed in NotificationShade. Call expand(True/False) to show tier-2 tiles.
    Brightness and volume sliders stay visible (not gated on expand).
    """

    def __init__(self, dnd_state: object | None = None,
                 focus_state: object | None = None,
                 nope_state: object | None = None,
                 on_nope_changed=None,
                 hud: object | None = None,
                 config: ShellConfig | None = None,
                 on_open_settings: object | None = None,
                 on_open_uri: object | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class('qa-panel')
        ensure_shade_icons()

        self._dnd = dnd_state
        self._focus = focus_state
        self._nope = nope_state
        self._on_nope_changed = on_nope_changed
        self._on_open_settings = on_open_settings
        self._on_open_uri = on_open_uri
        # Volume/brightness HUD overlay (plan T3/T4). Optional: when absent the
        # sliders still adjust brightness/volume, just without an on-screen
        # indicator (silent absence).
        self._hud = hud
        # The shade threads its LIVE config down so theme == 'custom' renders
        # the derived palette; the fallback keeps direct no-arg construction
        # working (pre-existing snapshot behavior).
        self._config = config if config is not None else ShellConfig()
        self._tile_buttons: dict[str, Gtk.ToggleButton] = {}
        self._tile_state: dict[str, bool] = {}
        self._tile_details: dict[str, str] = {}
        self._state_labels: dict[str, Gtk.Label] = {}
        self._readouts: dict[str, Gtk.Label] = {}
        self._updating = False
        self._als = ALSBrightness()
        self._location = LocationState(on_change=self._on_location_changed)
        self._captions = _make_captions_controller(self._on_captions_changed)
        # Hardware gates (torch/ALS/hotspot/location) cache after first probe
        # so rebuilds never re-hit D-Bus or sysfs from the main thread.
        self._hw_gate_cache: dict[str, bool] = {}
        self._worker_threads: list = []
        self._slider_pending: dict[str, int] = {}
        self._slider_timers: dict[str, int] = {}
        self._slider_touched: dict[str, float] = {}
        self._syncing_sliders = False
        # Per-tile tap generation: a probe that started before the latest
        # tap (or while its toggle is still in flight) never paints.
        self._tile_gen: dict[str, int] = {}
        self._tile_inflight: set[str] = set()
        # The wide tiles (shade_tiles.WideTile) by key, and the radio tiles
        # greyed because their hardware is missing (key -> state line).
        self._tile_views: dict[str, shade_tiles.WideTile] = {}
        self._unavailable: dict[str, str] = {}
        self._slider_appliers = {
            'bright': self._apply_brightness,
            'vol': _set_volume_pct,
        }

        self._theme_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._theme_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3,
        )
        self.apply_theme()

        # Fast tier only: the slow D-Bus gates (hotspot/location) fill in
        # from a worker so first paint never waits on service timeouts.
        self._build()
        self._probe_slow_gates_async()
        self._connect_captions_async()
        self.refresh_states()
        self._subscribe_hardware_signals()

    def apply_theme(self, preset: ThemePreset | None = None) -> None:
        """Reload this panel's single display-level sheet.

        The shade forwards its own hot-reload here so tiles restyle too.
        """
        try:
            resolved = preset if preset is not None else self._display_preset()
        except Exception:
            return
        try:
            self._theme_provider.load_from_data(
                theme_css(resolved).encode('utf-8'))
        except Exception:
            log_exc('apply_theme: _theme_provider.load_from_data')

    def _display_preset(self) -> ThemePreset:
        """Preset this panel renders with: window.resolve_theme over the
        injected config, so theme == 'custom' derives its palette instead of
        falling back to the default preset (W1-B). Lazy import: window.py
        sits above this module in the shell stack, and a module-level import
        would drag its GTK requirements into headless contexts that import
        quick_actions for its tile/slider logic.
        """
        from window import resolve_theme
        return resolve_theme(self._config)

    def _cached_gate(self, key: str, probe: Callable[[], bool]) -> bool:
        """Hardware-gate probe with a per-panel cache.

        Panels built headlessly in tests carry no cache and probe directly.
        """
        cache = getattr(self, '_hw_gate_cache', None)
        if cache is None:
            return bool(probe())
        if key not in cache:
            cache[key] = bool(probe())
        return cache[key]

    def invalidate_gate_cache(self, key: str | None = None) -> None:
        """Forget cached hardware gates (e.g. geoclue restarted)."""
        cache = getattr(self, '_hw_gate_cache', None)
        if cache is None:
            return
        if key is None:
            cache.clear()
        else:
            cache.pop(key, None)

    def _tiles(self, include_slow_gates: bool = True) -> list[_TileDef]:
        tiles = []
        cache = getattr(self, '_hw_gate_cache', None)
        for tile in _TILES:
            # Hardware/service-gated tiles stay hidden without their backend
            if tile.key == 'auto_br' and not self._cached_gate(
                    'auto_br', self._als.available):
                continue
            if tile.key == 'torch' and not self._cached_gate(
                    'torch',
                    lambda: bool(_torch_leds())):
                continue
            if tile.key == 'record' and not self._cached_gate(
                    'record', _recorder_available):
                continue
            if tile.key == 'captions':
                if not self._cached_gate('captions', _captions_installed):
                    continue
                tile = tile._replace(
                    get_state=lambda: _get_captions_state(self),
                    set_state=lambda v: _set_captions_state(self, v),
                )
            if tile.key == 'hotspot':
                if (not include_slow_gates and cache is not None
                        and 'hotspot' not in cache):
                    continue
                if not self._cached_gate('hotspot', _nm_has_wifi_device):
                    continue
            if tile.key == 'night' and not self._cached_gate(
                    'night', _night_light_available):
                continue
            if tile.key == 'tailscale':
                if not self._cached_gate('tailscale', _tailscale_available):
                    continue
                tile = tile._replace(set_state=self._set_tailscale)
            if tile.key == 'location':
                if (not include_slow_gates and cache is not None
                        and 'location' not in cache):
                    continue
                if not self._cached_gate('location', self._location.available):
                    continue
                tile = tile._replace(
                    get_state=lambda: bool(self._location.is_active()),
                    set_state=self._location.set_enabled,
                )
            if tile.key == 'dnd':
                if self._dnd is None:
                    continue
                tile = tile._replace(
                    get_state=lambda: bool(self._dnd.is_active()),
                    set_state=lambda v: self._dnd.set_enabled(v),
                )
            if tile.key == 'focus':
                if self._focus is None:
                    continue
                tile = tile._replace(
                    get_state=lambda: bool(self._focus.is_active()),
                    set_state=lambda v: self._focus.set_enabled(v),
                )
            if tile.key == 'caffeine':
                # Always available (no hardware); the auto-off reads the
                # panel's live config.
                tile = tile._replace(
                    set_state=lambda v: _set_caffeine_state(
                        v, getattr(self, '_config', None)))
            if tile.key == 'nope':
                if getattr(self, '_nope', None) is None:
                    continue
                tile = tile._replace(
                    get_state=lambda: bool(self._nope.is_active()),
                    set_state=self._set_nope,
                )
            tiles.append(tile)
        return tiles

    def _spawn_panel_worker(self, target: Callable[[], None]):
        """Run target off the main thread, tracked for tests to join."""
        thread = _spawn_worker_thread(target)
        workers = getattr(self, '_worker_threads', None)
        if workers is None:
            self._worker_threads = workers = []
        if thread is not None:
            workers.append(thread)
        return thread

    def _probe_slow_gates_async(self) -> None:
        """Resolve the D-Bus hardware gates (hotspot/location) off-thread.

        First paint only ever waits on the fast sysfs/None gates; newly
        available tiles are inserted (in tier order) when the probe lands.
        """
        cache = getattr(self, '_hw_gate_cache', None)
        if cache is None:
            return
        pending = [k for k in ('hotspot', 'location') if k not in cache]
        if not pending:
            return

        def _work() -> None:
            fresh: dict[str, bool] = {}
            try:
                if 'hotspot' in pending:
                    try:
                        fresh['hotspot'] = bool(_nm_has_wifi_device())
                    except Exception:
                        fresh['hotspot'] = False
                if 'location' in pending:
                    try:
                        fresh['location'] = bool(self._location.available())
                    except Exception:
                        fresh['location'] = False
            except Exception:
                return
            _post_to_main(self._finish_slow_gates, fresh)

        self._spawn_panel_worker(_work)

    def _finish_slow_gates(self, fresh: dict[str, bool] | None) -> bool:
        cache = getattr(self, '_hw_gate_cache', None)
        if cache is not None:
            for key, value in (fresh or {}).items():
                cache.setdefault(key, bool(value))
        # Re-lay out every tile in the configured order: a tile that was
        # waiting on its probe lands where the layout puts it, greyed when
        # the probe found nothing.
        try:
            self._render_tiles()
        except Exception:
            log_exc('quick_actions._finish_slow_gates: _render_tiles')
        try:
            self.refresh_states()
        except Exception:
            log_exc('quick_actions._finish_slow_gates: refresh_states')
        return False

    # ---- layout: the configured tiles, collapsed row, pages, edit mode ----

    def _layout(self) -> list[str]:
        """The configured tile order (config quick_tiles)."""
        layout = getattr(getattr(self, '_config', None), 'quick_tiles', None)
        return shade_model.sanitize(layout)

    def _page_size(self) -> int:
        return shade_model.page_size(getattr(
            getattr(self, '_config', None), 'quick_tiles_page_size', None))

    def _tile_plan(self) -> tuple[list[tuple[str, _TileDef | None]], set[str]]:
        """(shown, hidden): the layout's tiles as (key, tile) pairs, tile
        None for a tile whose hardware or service is missing (drawn
        greyed), and the keys left off the sheet: software that is not
        installed, states the shell did not pass in, and slow probes that
        have not answered yet."""
        usable = {t.key: t for t in self._tiles(include_slow_gates=False)}
        cache = getattr(self, '_hw_gate_cache', None) or {}
        shown: list[tuple[str, _TileDef | None]] = []
        hidden: set[str] = set()
        for info in shade_model.CATALOG:
            key = info.key
            if key in usable:
                continue
            if key in ('hotspot', 'location') and key not in cache:
                hidden.add(key)
            elif key in shade_model.HIDE_WHEN_MISSING or key in _STATE_TILES:
                hidden.add(key)
        for key in self._layout():
            if key in usable:
                shown.append((key, usable[key]))
            elif key not in hidden:
                shown.append((key, None))
        return shown, hidden

    def _view_for(self, key: str, tile: _TileDef | None):
        views = self._views()
        view = views.get(key)
        buttons = self._tile_buttons
        if tile is not None and (view is None or key not in buttons):
            # A greyed tile whose probe now finds the hardware: rebuild it
            # with its toggle wired.
            self._make_tile(tile)
            view = views[key]
        elif view is None:
            view = shade_tiles.WideTile(key)
            views[key] = view
        if tile is None:
            view.set_unavailable(self._unavailable_reason(key) or
                                 shade_model.UNAVAILABLE.get(key, 'Unavailable'))
        else:
            view.set_unavailable(self._unavailable_reason(key))
        return view

    def _views(self) -> dict:
        views = getattr(self, '_tile_views', None)
        if views is None:
            self._tile_views = views = {}
        return views

    def _unavailable_reason(self, key: str) -> str | None:
        return (getattr(self, '_unavailable', None) or {}).get(key)

    def _render_tiles(self) -> None:
        """Put each tile where the mode wants it: the first QUICK_COUNT in
        the collapsed row, every tile on the expanded pages, or the edit
        grid. One widget per tile moves between them."""
        if getattr(self, 'tier1_grid', None) is None:
            return
        shown, hidden = self._tile_plan()
        self._hidden_tiles = hidden
        views = [self._view_for(key, tile) for key, tile in shown]
        for view in self._views().values():
            shade_tiles.detach(view.root)
        for grid in list(getattr(self, '_page_grids', None) or []):
            shade_tiles.detach(grid)
        self._page_grids = []
        editing = bool(getattr(self, '_editing', False))
        expanded = bool(getattr(self, '_expanded', False))
        detail = getattr(self, '_detail_key', None) is not None
        self.tier1_grid.set_visible(not expanded and not editing and not detail)
        edit_box = getattr(self, '_edit_box', None)
        if edit_box is not None:
            edit_box.set_visible(editing and not detail)
        if editing:
            self._render_edit([key for key, _tile in shown], hidden)
            return
        cols = _TILE_COLUMNS
        if not expanded:
            shade_tiles.place(
                self.tier1_grid,
                [v.root for v in views[:shade_model.QUICK_COUNT]], cols)
            return
        pages = shade_model.pages([v.key for v in views], self._page_size())
        by_key = {v.key: v for v in views}
        stack = getattr(self, '_pages', None)
        for idx, keys in enumerate(pages):
            grid = Gtk.Grid(row_spacing=8, column_spacing=8,
                            column_homogeneous=True)
            shade_tiles.place(grid, [by_key[k].root for k in keys], cols)
            if not keys:
                grid.attach(_hint_label('No tiles. Tap the pencil to add some.'),
                            0, 0, cols, 1)
            self._page_grids.append(grid)
            if stack is not None:
                stack.add_named(grid, f'page{idx}')
        self._show_page(getattr(self, '_page', 0))

    def _show_page(self, page: int) -> None:
        grids = getattr(self, '_page_grids', None) or []
        count = max(1, len(grids))
        self._page = max(0, min(count - 1, int(page)))
        stack = getattr(self, '_pages', None)
        if stack is not None and grids:
            try:
                stack.set_visible_child(grids[self._page])
            except Exception:
                log_exc('quick_actions._show_page: set_visible_child')
        dots = getattr(self, '_dots', None)
        if dots is not None:
            dots.set_text(shade_model.page_dots(len(grids), self._page))

    def _on_pages_drag_end(self, _gesture, dx: float, _dy: float) -> None:
        stack = getattr(self, '_pages', None)
        width = stack.get_width() if stack is not None else 0
        elapsed = max(0.001, time.monotonic() - getattr(
            self, '_page_drag_t0', time.monotonic()))
        velocity = dx / elapsed
        count = len(getattr(self, '_page_grids', None) or [])
        self._show_page(shade_model.page_release(
            dx, velocity, width, getattr(self, '_page', 0), count))

    def _on_pages_drag_begin(self, *_args) -> None:
        self._page_drag_t0 = time.monotonic()

    # ---- edit mode --------------------------------------------------------

    def set_editing(self, editing: bool) -> None:
        self._editing = bool(editing)
        self._lifted = None
        self._disarm_reset()
        self._render_tiles()

    def _save_layout(self, layout: list[str]) -> None:
        config = getattr(self, '_config', None)
        setter = getattr(config, 'set_quick_tiles', None)
        if callable(setter):
            try:
                setter(layout)
            except Exception:
                log_exc('quick_actions._save_layout: set_quick_tiles')
        elif config is not None:
            try:
                config.quick_tiles = shade_model.sanitize(layout)
            except Exception:
                log_exc('quick_actions._save_layout: quick_tiles')
        self._render_tiles()

    def _edit_tap(self, key: str) -> None:
        """Tap in edit mode: drop a lifted tile here, else remove it."""
        lifted = getattr(self, '_lifted', None)
        if lifted is not None and lifted != key:
            self._edit_move_key(lifted, key)
            return
        self._lifted = None
        self._save_layout(shade_model.remove(self._layout(), key))

    def _edit_add(self, key: str) -> None:
        self._lifted = None
        self._save_layout(shade_model.add(self._layout(), key))

    def _edit_lift(self, key: str) -> None:
        self._lifted = key
        for btn in getattr(self, '_edit_tiles', None) or []:
            try:
                if getattr(btn, 'xx_tile_key', None) == key:
                    btn.add_css_class('lifted')
                else:
                    btn.remove_css_class('lifted')
            except Exception:
                log_exc('quick_actions._edit_lift: css')

    def _edit_move_key(self, src: str, dst: str) -> None:
        layout = self._layout()
        self._lifted = None
        if src not in layout or dst not in layout:
            self._render_tiles()
            return
        self._save_layout(shade_model.move(
            layout, layout.index(src), layout.index(dst)))

    def _edit_drop(self, x: float, y: float) -> None:
        """Drop the lifted tile on the grid slot under (x, y) (grid
        coordinates); the slot comes from shade_model.index_at."""
        lifted = getattr(self, '_lifted', None)
        keys = list(getattr(self, '_edit_keys', None) or [])
        if lifted is None or lifted not in keys:
            return
        cell_w, cell_h = getattr(self, '_edit_cell', (0, 0))
        slot = shade_model.index_at(x, y, _TILE_COLUMNS, cell_w, cell_h,
                                    len(keys))
        if slot < 0:
            return
        self._edit_move_key(lifted, keys[slot])

    def _on_edit_drag_begin(self, _gesture, x: float, y: float) -> None:
        self._edit_drag_start = (x, y)
        grid = getattr(self, '_edit_grid', None)
        keys = getattr(self, '_edit_keys', None) or []
        if grid is None or not keys:
            return
        try:
            width = grid.get_width()
            rows = max(1, -(-len(keys) // _TILE_COLUMNS))
            self._edit_cell = (width / _TILE_COLUMNS,
                               grid.get_height() / rows)
        except Exception:
            log_exc('quick_actions._on_edit_drag_begin: size')

    def _on_edit_drag_end(self, _gesture, dx: float, dy: float) -> None:
        if getattr(self, '_lifted', None) is None:
            return
        if abs(dx) < shade_model.ROW_DRAG_PX and abs(dy) < shade_model.ROW_DRAG_PX:
            return  # held without moving: stays lifted for a tap to place
        x0, y0 = getattr(self, '_edit_drag_start', (0.0, 0.0))
        self._edit_drop(x0 + dx, y0 + dy)

    def _on_reset(self) -> None:
        if getattr(self, '_reset_armed', None) is None:
            self._arm_reset()
            return
        self._disarm_reset()
        self._lifted = None
        self._save_layout(shade_model.defaults())

    def _arm_reset(self) -> None:
        btn = getattr(self, '_reset_btn', None)
        if btn is not None:
            btn.set_label('Reset?')
            btn.add_css_class('confirm')
        try:
            self._reset_armed = GLib.timeout_add(
                shade_model.CONFIRM_MS, self._disarm_reset)
        except Exception:
            self._reset_armed = 0

    def _disarm_reset(self) -> bool:
        timer = getattr(self, '_reset_armed', None)
        self._reset_armed = None
        if timer:
            try:
                GLib.source_remove(timer)
            except Exception:
                log_exc('quick_actions._disarm_reset: source_remove')
        btn = getattr(self, '_reset_btn', None)
        if btn is not None:
            btn.set_label('Reset')
            btn.remove_css_class('confirm')
        return False

    def _render_edit(self, keys: list[str], hidden: set[str]) -> None:
        box = getattr(self, '_edit_box', None)
        if box is None:
            return
        shade_tiles.clear(box)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        title = Gtk.Label(label='Edit tiles', xalign=0)
        title.add_css_class('qa-edit-title')
        title.set_hexpand(True)
        header.append(title)
        self._reset_btn = shade_tiles.text_button(
            'Reset', 'Put the default tiles back', self._on_reset)
        self._reset_btn.set_sensitive(not shade_model.is_default(self._layout()))
        header.append(self._reset_btn)
        header.append(shade_tiles.text_button(
            'Done', 'Leave edit mode', lambda: self.set_editing(False)))
        box.append(header)
        box.append(_hint_label(
            'Tap a tile to remove it. Hold and drag to move it.'))
        grid = Gtk.Grid(row_spacing=8, column_spacing=8,
                        column_homogeneous=True)
        self._edit_tiles = []
        for key in keys:
            btn = shade_tiles.edit_tile(key, False, self._edit_tap)
            hold = Gtk.GestureLongPress.new()
            hold.set_delay_factor(shade_model.EDIT_HOLD_MS / 500)
            hold.connect('pressed', lambda _g, _x, _y, k=key: self._edit_lift(k))
            btn.add_controller(hold)
            self._edit_tiles.append(btn)
        shade_tiles.place(grid, self._edit_tiles, _TILE_COLUMNS)
        drag = Gtk.GestureDrag.new()
        drag.connect('drag-begin', self._on_edit_drag_begin)
        drag.connect('drag-end', self._on_edit_drag_end)
        grid.add_controller(drag)
        self._edit_grid = grid
        self._edit_keys = list(keys)
        if not keys:
            box.append(_hint_label('No tiles on the sheet.'))
        box.append(grid)
        section = Gtk.Label(label='ADD TILES', xalign=0)
        section.add_css_class('qa-edit-section')
        box.append(section)
        spare = shade_model.available(self._layout(), hidden)
        if spare:
            add_grid = Gtk.Grid(row_spacing=8, column_spacing=8,
                                column_homogeneous=True)
            shade_tiles.place(
                add_grid,
                [shade_tiles.edit_tile(k, True, self._edit_add) for k in spare],
                _TILE_COLUMNS)
            box.append(add_grid)
        else:
            box.append(_hint_label('Every tile is on the sheet.'))

    # ---- detail panels ----------------------------------------------------

    def _has_detail(self, key: str) -> bool:
        info = shade_model.info(key)
        return bool((info is not None and info.panel)
                    or tile_settings_section(key) is not None
                    or key == 'captions')

    def _open_tile_detail(self, key: str) -> None:
        """The chevron: Wi-Fi and Bluetooth open their panel inside the
        sheet; the rest open their Settings section (as a hold does)."""
        info = shade_model.info(key)
        if info is not None and info.panel and self._show_detail_panel(key):
            return
        self._open_tile_settings(key)

    def _show_detail_panel(self, key: str) -> bool:
        box = getattr(self, '_detail_box', None)
        if box is None:
            return False
        try:
            import shade_panels
            panel = shade_panels.make_panel(
                key, on_back=self.close_detail,
                on_open_settings=lambda: self._open_tile_settings(key),
                spawn=self._spawn_panel_worker, post=_post_to_main,
                on_changed=self.refresh_states)
        except Exception:
            log_exc('quick_actions._show_detail_panel: make_panel')
            return False
        if panel is None:
            return False
        shade_tiles.clear(box)
        box.append(panel.root)
        self._detail = panel
        self._detail_key = key
        box.set_visible(True)
        self._render_tiles()
        self.tier2_grid.set_visible(False)
        try:
            panel.refresh()
        except Exception:
            log_exc('quick_actions._show_detail_panel: refresh')
        return True

    def close_detail(self) -> None:
        panel = getattr(self, '_detail', None)
        if panel is not None:
            try:
                panel.close()
            except Exception:
                log_exc('quick_actions.close_detail: close')
        self._detail = None
        self._detail_key = None
        box = getattr(self, '_detail_box', None)
        if box is not None:
            box.set_visible(False)
            shade_tiles.clear(box)
        tier2 = getattr(self, 'tier2_grid', None)
        if tier2 is not None:
            tier2.set_visible(bool(getattr(self, '_expanded', False))
                              and not getattr(self, '_editing', False))
        self._render_tiles()

    def _build(self) -> None:
        self._expanded = False
        self._editing = False
        self._page = 0
        self._detail_key = None
        # Collapsed: the first QUICK_COUNT tiles, two wide columns.
        self.tier1_grid = Gtk.Grid(row_spacing=8, column_spacing=8,
                                   column_homogeneous=True)
        # Expanded: every tile in pages, page dots and the pencil below.
        self.tier2_grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                  spacing=0)
        self._pages = Gtk.Stack()
        self._pages.set_transition_type(
            Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._pages.set_transition_duration(shade_model.REVEAL_MS)
        self._pages.set_vhomogeneous(False)
        swipe = Gtk.GestureDrag.new()
        swipe.connect('drag-begin', self._on_pages_drag_begin)
        swipe.connect('drag-end', self._on_pages_drag_end)
        self._pages.add_controller(swipe)
        self.tier2_grid.append(self._pages)
        bar = Gtk.CenterBox()
        bar.add_css_class('qa-pager-bar')
        self._dots = Gtk.Label(label='')
        self._dots.add_css_class('qa-dots')
        bar.set_center_widget(self._dots)
        self._edit_btn = shade_tiles.glyph_button(
            shade_model.GLYPH_EDIT, 'Edit tiles',
            lambda: self.set_editing(True))
        bar.set_end_widget(self._edit_btn)
        self.tier2_grid.append(bar)
        self._edit_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                 spacing=0)
        self._detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                   spacing=0)

        # Zero-height hook kept for the expand contract.
        self.sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        self.sep.add_css_class('qa-sep')

        self.sliders_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.sliders_box.add_css_class('qa-sliders')

        self._build_sliders()

        self.append(self.tier1_grid)
        self.append(self.tier2_grid)
        self.append(self._edit_box)
        self.append(self._detail_box)
        self.append(self.sep)
        self.append(self.sliders_box)

        self.tier2_grid.set_visible(False)
        self._edit_box.set_visible(False)
        self._detail_box.set_visible(False)
        self.sep.set_visible(False)
        self.sliders_box.set_visible(True)
        self._render_tiles()
        self._sync_sliders_to_live_state_async()

    def _make_tile(self, tile: _TileDef):
        # A wide tile: glyph, title, live state line and, for tiles with
        # details, a chevron. The toggle and state label stay reachable
        # for the async SSID/device refreshes.
        view = shade_tiles.WideTile(
            tile.key,
            on_toggle=lambda b: self._on_tile_toggled(b, tile),
            on_detail=self._open_tile_detail,
            chevron=self._has_detail(tile.key))
        btn = view.button
        btn.set_hexpand(True)
        view.state.set_text(_TILE_NEUTRAL_TEXT)
        self._state_labels[tile.key] = view.state
        self._wire_tile_press(btn, tile)
        self._tile_buttons[tile.key] = btn
        self._views()[tile.key] = view
        return view.root

    def _wire_tile_press(self, btn: Gtk.ToggleButton, tile: _TileDef) -> None:
        """Long-press wiring for one tile, factored out of _make_tile so
        headless tests drive the exact mapping without constructing real
        widgets (real Gtk segfaults without a display)."""
        if tile.key == 'focus':
            # Take a break is offered where a paused app is tapped (the
            # shell's sheet); the shade has no menu of its own for it.
            return
        settings_press = Gtk.GestureLongPress.new()
        settings_press.set_touch_only(False)
        settings_press.connect(
            'pressed', self._on_tile_long_press, tile.key)
        btn.add_controller(settings_press)

    def _on_tile_long_press(self, gesture: Gtk.GestureLongPress,
                            _x: float, _y: float, key: str) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._open_tile_settings(key)

    def _open_tile_settings(self, key: str) -> None:
        if key == 'captions':
            # Long-press opens the overlay's model screen, not Settings.
            ctrl = _captions_controller(self)
            try:
                if ctrl is not None:
                    ctrl.open_model_screen()
                else:
                    _open_captions_overlay()
            except Exception:
                log_exc('_on_tile_long_press: ctrl.open_model_screen')
            return
        callback = getattr(self, '_on_open_settings', None)
        if not callable(callback):
            return
        section = tile_settings_section(key)
        try:
            callback(section)
        except TypeError:
            try:
                callback()
            except Exception:
                log_exc('quick_actions._on_tile_long_press: callback')

    def _build_sliders(self) -> None:
        # Two flat rows: a glyph, a 2 px track with a 4x20 thumb and an
        # "NN%" readout. Tapping the volume glyph mutes.
        readouts = getattr(self, '_readouts', None)
        if readouts is None:
            self._readouts = readouts = {}
        for label_text, key, glyph in [
                ('Brightness', 'bright', shade_model.GLYPH_BRIGHTNESS),
                ('Volume', 'vol', shade_model.GLYPH_VOLUME)]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class('qa-row')
            icon = self._slider_glyph(key, glyph, label_text)
            slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            slider.add_css_class('shade-slider')
            slider.set_hexpand(True)
            slider.set_draw_value(False)
            slider.set_tooltip_text(label_text)
            slider.set_value(_SLIDER_DEFAULT_PCT)
            readout = Gtk.Label(label=shade_model.slider_text(_SLIDER_DEFAULT_PCT),
                                xalign=1)
            readout.add_css_class('qa-readout')
            readouts[key] = readout
            if key == 'bright':
                # Adjust brightness AND flash the level on the HUD (T4).
                slider.connect(
                    'value-changed',
                    lambda s: self._on_brightness_changed(int(s.get_value())))
            else:
                slider.connect(
                    'value-changed',
                    lambda s: self._on_volume_changed(int(s.get_value())))
            row.append(icon)
            row.append(slider)
            row.append(readout)
            self.sliders_box.append(row)

            if key == 'bright':
                self._bright_slider = slider
                self._bright_row = row
                row.set_visible(_has_backlight())
            else:
                self._vol_slider = slider

    def _slider_glyph(self, key: str, glyph: str, label_text: str):
        """The glyph at a slider's start: text, never an image. The volume
        glyph is a button that mutes."""
        if key == 'vol':
            icon = Gtk.Button(label=glyph)
            icon.connect('clicked', lambda _b: self._toggle_mute())
            icon.set_tooltip_text('Mute')
            self._vol_glyph = icon
        else:
            icon = Gtk.Label(label=glyph)
            icon.set_tooltip_text(label_text)
        icon.add_css_class('qa-slider-glyph')
        return icon

    def _toggle_mute(self) -> None:
        """The volume glyph: mute or unmute the default sink, then show
        the muted glyph from what pactl reads back."""
        def _work() -> None:
            muted = _toggle_sink_mute()
            _post_to_main(self._apply_muted, muted)

        self._spawn_panel_worker(_work)

    def _apply_muted(self, muted: bool | None) -> bool:
        glyph = getattr(self, '_vol_glyph', None)
        if glyph is not None and muted is not None:
            glyph.set_label(shade_model.GLYPH_MUTED if muted
                            else shade_model.GLYPH_VOLUME)
            glyph.set_tooltip_text('Unmute' if muted else 'Mute')
        return False


    def _set_readout(self, key: str, pct: int) -> None:
        readout = (getattr(self, '_readouts', None) or {}).get(key)
        if readout is None:
            return
        try:
            readout.set_text(shade_model.slider_text(pct))
        except Exception:
            log_exc('quick_actions._set_readout: readout.set_text')

    def _on_brightness_changed(self, pct: int) -> None:
        """Brightness slider moved: the trailing value is applied (with a HUD
        flash) once per drag after the debounce window."""
        self._set_readout('bright', pct)
        self._queue_slider_apply('bright', pct)

    def _on_volume_changed(self, pct: int) -> None:
        self._set_readout('vol', pct)
        self._queue_slider_apply('vol', pct)

    def _queue_slider_apply(self, key: str, pct: int) -> None:
        if self._syncing_sliders:
            return
        touched = getattr(self, '_slider_touched', None)
        if touched is not None:
            touched[key] = time.monotonic()
        self._slider_pending[key] = pct
        timer = self._slider_timers.get(key)
        if timer is not None:
            GLib.source_remove(timer)
        self._slider_timers[key] = GLib.timeout_add(
            _SLIDER_APPLY_DEBOUNCE_MS, self._flush_slider_apply, key)

    def _flush_slider_apply(self, key: str) -> bool:
        self._slider_timers.pop(key, None)
        pct = self._slider_pending.pop(key, None)
        if pct is not None:
            self._slider_appliers[key](pct)
        return False

    def _apply_brightness(self, pct: int) -> None:
        # No HUD flash: the owner doesn't want a brightness popup; the slider
        # itself shows the level.
        _set_brightness_pct(pct)

    def _bump_tile_gen(self, key: str) -> int:
        gens = getattr(self, '_tile_gen', None)
        if gens is None:
            self._tile_gen = gens = {}
        gens[key] = gens.get(key, 0) + 1
        return gens[key]

    def _toggle_on_worker(self, tile: _TileDef, new_state: bool) -> None:
        """System toggles: write and read back off the GTK loop. The tile
        shows the request until the read-back lands, then what the system
        reports; a refused or failed write turns it back."""
        key = tile.key
        before = (getattr(self, '_tile_state', None) or {}).get(key, not new_state)
        gen = self._bump_tile_gen(key)
        inflight = getattr(self, '_tile_inflight', None)
        if inflight is None:
            self._tile_inflight = inflight = set()
        inflight.add(key)
        self._apply_tile_ui(key, new_state)

        def _work() -> None:
            try:
                tile.set_state(new_state)
            except Exception:
                log_exc('quick_actions._work: tile.set_state')
            try:
                actual = tile.get_state()
            except Exception:
                actual = None
            _post_to_main(self._finish_toggle, key, gen, actual, before)

        self._spawn_panel_worker(_work)

    def _finish_toggle(self, key: str, gen: int, actual: bool | None,
                       before: bool) -> bool:
        if (getattr(self, '_tile_gen', None) or {}).get(key, 0) != gen:
            return False
        inflight = getattr(self, '_tile_inflight', None)
        if inflight is not None:
            inflight.discard(key)
        self._apply_tile_state(key, bool(before) if actual is None else bool(actual))
        return False

    def _on_tile_toggled(self, btn: Gtk.ToggleButton, tile: _TileDef) -> None:
        if self._updating:
            return
        new_state = btn.get_active()
        if tile.key in _WORKER_TOGGLE_KEYS:
            self._toggle_on_worker(tile, new_state)
            return
        self._bump_tile_gen(tile.key)
        if tile.key == 'auto_br':
            self._toggle_auto_brightness(new_state)
        else:
            # Setters are single synchronous property writes (no scans, no
            # long timeouts); the location test pins the immediate snap-back,
            # so toggles stay on the main thread by allow-list entry.
            try:
                tile.set_state(new_state)
            except Exception:
                log_exc('quick_actions._on_tile_toggled: tile.set_state')
        if tile.key == 'location':
            # Registration may have failed: show the actual state, never the
            # requested one.
            self._apply_tile_state(tile.key, self._location.is_active())
            return
        if tile.key == 'captions':
            # Async Start/Stop: paint the controller state
            # (starting/error), never the requested toggle.
            self._refresh_captions_ui()
            return
        if tile.key in ('dnd', 'focus', 'nope'):
            # Derived states: a schedule or Nope's break budget can keep
            # one on, so paint what the state reads now, not the request.
            try:
                actual = bool(tile.get_state())
            except Exception:
                actual = new_state
            self._apply_tile_state(tile.key, actual)
            return
        if tile.key == 'tailscale':
            # up/down finish on a worker; show progress (dashed WORKING
            # border), then the real state
            lbl = self._state_labels.get('tailscale')
            if lbl is not None:
                lbl.set_text(_TILE_NEUTRAL_TEXT)
            self._set_tile_class('tailscale', 'working', True)
            self._set_tile_class('tailscale', 'attention', False)
            return
        if tile.key in _READBACK_TOGGLE_KEYS:
            try:
                actual = tile.get_state()
            except Exception:
                actual = None
            if actual is not None:
                self._apply_tile_state(tile.key, bool(actual))
                return
        self._apply_tile_ui(tile.key, new_state)

    def _set_nope(self, enabled: bool) -> None:
        """Shade tap: toggle derived state, then let the shell close what
        is already open (the panel never touches toplevels itself)."""
        nope = getattr(self, '_nope', None)
        if nope is None:
            return
        try:
            if enabled:
                nope.set_enabled(True)
                nope.set_force()
            elif nope.is_active():
                nope.toggle()
            active = bool(nope.is_active())
        except Exception:
            return
        try:
            self.refresh_states()
        except Exception:
            log_exc('quick_actions._set_nope: refresh_states')
        callback = getattr(self, '_on_nope_changed', None)
        if callable(callback):
            try:
                callback(active)
            except Exception:
                log_exc('quick_actions._set_nope: callback')

    def _set_tailscale(self, enabled: bool) -> None:
        def _work() -> None:
            import tailscale
            try:
                result = tailscale.up() if enabled else tailscale.down()
            except Exception:
                result = tailscale.status()
            _post_to_main(self._apply_tailscale, result)

        self._spawn_panel_worker(_work)

    def _apply_tailscale(self, result) -> bool:
        import tailscale
        self._set_tile_class('tailscale', 'working', False)
        self._apply_tile_state('tailscale', result.state == tailscale.RUNNING,
                               result.detail)
        opener = getattr(self, '_on_open_uri', None)
        if result.auth_url and callable(opener):
            try:
                opener(result.auth_url)
            except Exception:
                log_exc('quick_actions._apply_tailscale: opener')
        return False

    def _toggle_auto_brightness(self, enabled: bool) -> None:
        if enabled:
            if not self._als.available():
                # No ALS found — show tile as inactive
                GLib.idle_add(self._apply_tile_state, 'auto_br', False)
                return
            self._als.start()
            # Disable manual brightness slider while auto is active
            if hasattr(self, '_bright_slider'):
                self._bright_slider.set_sensitive(False)
        else:
            self._als.stop()
            if hasattr(self, '_bright_slider'):
                self._bright_slider.set_sensitive(True)

    def _on_location_changed(self) -> None:
        """Agent or daemon changed: re-probe geoclue on a worker (a bus
        round trip) and repaint on the main loop."""
        if self._tile_buttons.get('location') is None:
            return

        def _work() -> None:
            try:
                shown = bool(self._location.available())
            except Exception:
                shown = False
            _post_to_main(self._apply_location_gate, shown)

        self._spawn_panel_worker(_work)

    def _apply_location_gate(self, shown: bool) -> bool:
        btn = self._tile_buttons.get('location')
        if btn is None:
            return False
        cache = getattr(self, '_hw_gate_cache', None)
        if cache is not None:
            cache['location'] = bool(shown)
        view = (getattr(self, '_tile_views', None) or {}).get('location')
        if view is not None:
            # The tile stays where the layout puts it, greyed while
            # geoclue is gone, and says so.
            view.set_unavailable(
                None if shown else shade_model.UNAVAILABLE['location'])
            if not shown:
                self._tile_state['location'] = False
                return False
        else:
            btn.set_visible(shown)
        self._apply_tile_state('location',
                               shown and self._location.is_active())
        return False

    def _connect_captions_async(self) -> None:
        """Open the captions service off-thread; live state lands through
        the controller's on_change callback on the main loop."""
        ctrl = _captions_controller(self)
        if ctrl is None:
            return

        def _work() -> None:
            try:
                ctrl.connect()
            except Exception:
                log_exc('quick_actions._work: ctrl.connect')

        self._spawn_panel_worker(_work)

    def _on_captions_changed(self) -> None:
        try:
            self._refresh_captions_ui()
        except Exception:
            log_exc('quick_actions._on_captions_changed: _refresh_captions_ui')

    def _captions_visual(self) -> tuple:
        """(button_active, highlighted, label, error) from the controller."""
        ctrl = _captions_controller(self)
        if ctrl is None:
            raise RuntimeError('no captions controller')
        return (bool(ctrl.active),
                ctrl.tile_state in ('on', 'starting'),
                str(ctrl.label), ctrl.error)

    def _refresh_captions_ui(self) -> None:
        """Repaint the tile and the volume-row toggle from the controller."""
        try:
            button_active, _visual, _label, _error = self._captions_visual()
        except Exception:
            return
        self._updating = True
        try:
            btn = (getattr(self, '_tile_buttons', None) or {}).get('captions')
            if btn is not None:
                btn.set_active(button_active)
        except Exception:
            log_exc('quick_actions._refresh_captions_ui: () or {}).get')
        finally:
            self._updating = False
        self._paint_captions_tile()

    def _paint_captions_tile(self) -> None:
        try:
            _active, visual, label, error = self._captions_visual()
        except Exception:
            return
        btn = (getattr(self, '_tile_buttons', None) or {}).get('captions')
        if btn is not None:
            self._set_tile_class('captions', 'active', bool(visual))
            try:
                starting = _captions_controller(self).tile_state == 'starting'
            except Exception:
                starting = False
            self._set_tile_class('captions', 'working', starting)
            if error:
                try:
                    btn.set_tooltip_text(str(error))
                except Exception:
                    log_exc('_paint_captions_tile: btn.set_tooltip_text')
        lbl = (getattr(self, '_state_labels', None) or {}).get('captions')
        if lbl is not None:
            try:
                lbl.set_text(label)
            except Exception:
                log_exc('quick_actions._paint_captions_tile: lbl.set_text')

    def _query_tile_states(self) -> dict[str, bool]:
        """Read every tile state; blocking D-Bus goes here, off-thread."""
        states: dict[str, bool] = {}
        for tile in self._tiles():
            try:
                state = tile.get_state()
            except Exception:
                state = None
            if state is not None:
                states[tile.key] = state
        return states

    def _apply_queried_states(self, states: dict[str, bool] | None,
                              details: dict[str, str] | None = None,
                              gens: dict[str, int] | None = None,
                              unavailable: dict[str, str] | None = None
                              ) -> bool:
        if unavailable is not None:
            self._apply_presence(unavailable)
        if gens is not None:
            # Drop what a tap since the probe started (or a toggle still
            # being written) owns: an older read must not flip it back.
            now = getattr(self, '_tile_gen', None) or {}
            inflight = getattr(self, '_tile_inflight', None) or set()
            states = {k: v for k, v in (states or {}).items()
                      if k not in inflight and now.get(k, 0) == gens.get(k, 0)}
        if details is not None:
            try:
                self._tile_details = dict(details)
            except Exception:
                log_exc('quick_actions._apply_queried_states: dict')
        for key, state in (states or {}).items():
            try:
                if details is None:
                    self._apply_tile_state(key, state)
                else:
                    self._apply_tile_state(key, state, details.get(key))
            except Exception:
                log_exc('_apply_queried_states: _apply_tile_state')
        return False

    def _apply_presence(self, unavailable: dict[str, str]) -> None:
        """Grey the radio tiles whose hardware is missing (no modem, no
        Wi-Fi device, no Bluetooth adapter) and bring them back when it
        appears. Only the keys radio_presence decides are touched."""
        current = getattr(self, '_unavailable', None)
        if current is None:
            self._unavailable = current = {}
        for key in ('wifi', 'bt', 'data', 'airplane'):
            reason = (unavailable or {}).get(key)
            if current.get(key) == reason:
                continue
            if reason is None:
                current.pop(key, None)
            else:
                current[key] = reason
            view = (getattr(self, '_tile_views', None) or {}).get(key)
            if view is None:
                continue
            try:
                view.set_unavailable(reason)
                if reason is None:
                    self._apply_tile_ui(key, bool(self._tile_state.get(key)))
            except Exception:
                log_exc('quick_actions._apply_presence: set_unavailable')

    def _refresh_all_states(self) -> bool:
        self._apply_queried_states(self._query_tile_states())
        return False

    def _subscribe_hardware_signals(self) -> None:
        """Track external radio changes live.

        NetworkManager WirelessEnabled/WwanEnabled and BlueZ Adapter1
        Powered can move under us (gnome-control-center, rfkill, another
        session); PropertiesChanged on either re-reads tile states instead
        of showing stale switches until the next manual refresh.
        """
        try:
            bus = _dbus_system()
        except Exception:
            return
        if bus is None:
            return
        try:
            bus.signal_subscribe(
                'org.freedesktop.NetworkManager', _PROPS_IFACE,
                'PropertiesChanged', _NM_PATH, None,
                Gio.DBusSignalFlags.NONE,
                self._on_hardware_properties_changed, None,
            )
            bus.signal_subscribe(
                'org.bluez', _PROPS_IFACE, 'PropertiesChanged',
                _BLUEZ_ADAPTER_PATH, None, Gio.DBusSignalFlags.NONE,
                self._on_hardware_properties_changed, None,
            )
        except Exception:
            log_exc('_subscribe_hardware_signals: bus.signal_subscribe')

    def _on_hardware_properties_changed(
        self, _conn, _sender, path, _iface, _signal, params, _user_data,
    ) -> None:
        try:
            changed_iface, changed, _invalid = params.unpack()
        except Exception:
            return
        try:
            if path == _NM_PATH and changed_iface == _NM_IFACE:
                if any(k in changed for k in ('WirelessEnabled', 'WwanEnabled')):
                    self.refresh_states()
            elif (path == _BLUEZ_ADAPTER_PATH
                    and changed_iface == _BLUEZ_ADAPTER_IFACE):
                if 'Powered' in changed:
                    self.refresh_states()
        except Exception:
            log_exc('quick_actions._on_hardware_properties_changed: any')

    def _apply_tile_state(self, key: str, state: bool,
                            detail: str | None = None) -> None:
        self._tile_state[key] = state
        if detail is not None:
            try:
                self._tile_details[key] = detail
            except Exception:
                pass
        elif key in getattr(self, '_tile_details', {}):
            detail = self._tile_details[key]
        btn = self._tile_buttons.get(key)
        if btn:
            self._updating = True
            btn.set_active(state)
            self._updating = False
        self._apply_tile_ui(key, state, detail)

    def _apply_tile_ui(self, key: str, state: bool,
                       detail: str | None = None) -> None:
        if key == 'captions':
            self._paint_captions_tile()
            return
        if detail is None:
            stored = getattr(self, '_tile_details', None) or {}
            detail = stored.get(key)
        view = (getattr(self, '_tile_views', None) or {}).get(key)
        if view is not None and getattr(view, 'unavailable_reason', None):
            # The greyed tile keeps saying why and never looks switched on.
            self._set_tile_class(key, 'active', False)
            self._set_tile_class(key, 'attention', False)
            return
        self._set_tile_class(key, 'active', bool(state))
        self._set_tile_class(key, 'attention',
                             tile_needs_attention(key, state, detail))
        if view is not None:
            try:
                view.set_glyph(shade_model.tile_glyph(key, state, detail or ''))
            except Exception:
                log_exc('quick_actions._apply_tile_ui: set_glyph')
        lbl = self._state_labels.get(key)
        if lbl:
            lbl.set_text(format_tile_state(key, state, detail))

    def _set_tile_class(self, key: str, css: str, on: bool) -> None:
        """Toggle a look class (active/working/attention) on one tile:
        its toggle and, on a built panel, the whole wide tile."""
        view = (getattr(self, '_tile_views', None) or {}).get(key)
        if view is not None:
            try:
                view.set_class(css, on)
            except Exception:
                log_exc('quick_actions._set_tile_class: view.set_class')
            return
        btn = (getattr(self, '_tile_buttons', None) or {}).get(key)
        if btn is None:
            return
        try:
            if on:
                btn.add_css_class(css)
            else:
                btn.remove_css_class(css)
        except Exception:
            log_exc('quick_actions._set_tile_class: btn.add_css_class')

    def expand(self, expanded: bool) -> None:
        if not expanded:
            if getattr(self, '_detail_key', None) is not None:
                self.close_detail()
            self._editing = False
            self._page = 0
        self._expanded = bool(expanded)
        self.tier2_grid.set_visible(expanded)
        self.sep.set_visible(expanded)
        if getattr(self, '_pages', None) is not None:
            # Built panel: the same tile widgets move between the collapsed
            # row and the pages.
            self._render_tiles()
        if expanded:
            self._sync_sliders_to_live_state_async()

    def sync_sliders_async(self) -> None:
        """sync_sliders without blocking: the reads (brightnessctl,
        pactl) run on a worker and the values land on the main loop."""
        self._sync_sliders_to_live_state_async()

    def sync_sliders(self) -> None:
        self._sync_sliders_to_live_state()

    def _sync_sliders_to_live_state(self) -> None:
        # One getter batch per expand feeds every slider; the sync guard keeps
        # the set_value round-trip from queueing a redundant apply.
        bright, vol = _read_slider_values()
        self._apply_slider_values(bright, vol)

    def _slider_held(self, key: str) -> bool:
        """True while the finger owns this slider: a value is waiting to be
        applied or it moved within the hold window."""
        if key in (getattr(self, '_slider_pending', None) or {}):
            return True
        touched = (getattr(self, '_slider_touched', None) or {}).get(key)
        return (touched is not None
                and time.monotonic() - touched < _SLIDER_TOUCH_HOLD_SECS)

    def _apply_slider_values(self, bright: int, vol: int) -> bool:
        self._syncing_sliders = True
        try:
            if not self._slider_held('bright'):
                self._bright_slider.set_value(bright)
                self._set_readout('bright', bright)
            if not self._slider_held('vol'):
                self._vol_slider.set_value(vol)
                self._set_readout('vol', vol)
        finally:
            self._syncing_sliders = False
        return False

    def _sync_sliders_to_live_state_async(self) -> None:
        """brightnessctl/pactl reads leave the main thread on expand."""
        def _work() -> None:
            try:
                vals = _read_slider_values()
            except Exception:
                return
            _post_to_main(self._apply_slider_values, *vals)

        self._spawn_panel_worker(_work)

    def refresh_states(self) -> None:
        """Re-read every tile state off-thread; results apply on the main loop."""
        gens = dict(getattr(self, '_tile_gen', None) or {})

        def _work() -> None:
            try:
                states = self._query_tile_states()
            except Exception:
                return
            try:
                details = _query_tile_details()
            except Exception:
                details = {}
            try:
                nope = getattr(self, '_nope', None)
                if nope is not None:
                    detail = nope.tile_detail()
                    if detail:
                        details['nope'] = detail
            except Exception:
                log_exc('quick_actions._work: getattr')
            try:
                unavailable = _query_presence()
            except Exception:
                unavailable = None
            if unavailable is None:
                _post_to_main(self._apply_queried_states, states, details, gens)
            else:
                _post_to_main(self._apply_queried_states, states, details,
                              gens, unavailable)

        self._spawn_panel_worker(_work)
