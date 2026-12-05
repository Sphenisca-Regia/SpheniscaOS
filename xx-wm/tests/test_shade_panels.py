# SPDX-License-Identifier: MPL-2.0
"""The shade's Wi-Fi and Bluetooth detail panels: the pure row, status,
action and wording rules, then the panels themselves over stand-in Gtk
widgets with system_settings faked (no NetworkManager, no BlueZ)."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / 'launcher' / 'src'))
sys.path.insert(0, str(Path(__file__).parent.parent.parent / 'common'))

import quick_actions  # noqa: E402
import shade_model  # noqa: E402
import shade_panels as sp  # noqa: E402
import shade_tiles  # noqa: E402
import system_settings  # noqa: E402
from system_settings import BtDevice, WifiNetwork  # noqa: E402
from test_shade_tiles import _FAKE_GTK, _W  # noqa: E402


def _net(ssid, signal=50, security='WPA2', in_use=False):
    return WifiNetwork(ssid, signal, security, in_use)


def _dev(address='AA:BB:CC:DD:EE:01', name='Buds', paired=False,
         connected=False, **kw):
    return BtDevice(address, name, paired, connected, **kw)


# ----------------------------------------------------------------- Wi-Fi

class TestWifiRules:
    def test_signal_bucket_matches_tile_bars(self):
        assert [sp.signal_bucket(v) for v in (0, 1, 20, 21, 60, 100, 250)] \
            == [0, 0, 0, 1, 2, 4, 4]
        assert sp.signal_bucket(None) == 0
        assert sp.signal_bucket(float('nan')) == 0

    def test_rows_dedupe_split_and_sort(self):
        nets = [_net('Cafe', 30), _net('Home', 80, in_use=True),
                _net('Cafe', 70), _net('', 99), _net('attic', 70),
                _net('Open', 40, security='')]
        connected, available = sp.wifi_rows(nets, saved=['attic'])
        assert [r.ssid for r in connected] == ['Home']
        assert [r.ssid for r in available] == ['attic', 'Cafe', 'Open']
        cafe = available[1]
        assert cafe.signal == 70 and cafe.secured and not cafe.known
        assert available[0].known
        assert not available[2].secured

    def test_entries_sections(self):
        nets = [_net('Home', 80, in_use=True), _net('Cafe', 60)]
        entries = sp.wifi_entries(nets, ['Home', 'Office'], True)
        kinds = [(k, v if isinstance(v, str) else v.ssid) for k, v in entries]
        assert kinds == [('header', 'Connected'), ('network', 'Home'),
                         ('header', 'Available networks'),
                         ('network', 'Cafe'),
                         ('header', 'Saved, not in range'),
                         ('saved', 'Office')]

    def test_entries_off_and_searching(self):
        assert sp.wifi_entries([], [], False) == [('note', 'Wi-Fi is off')]
        assert ('note', 'Searching for networks…') in \
            sp.wifi_entries([], [], True, scanning=True)
        assert ('note', 'No networks found') in sp.wifi_entries([], [], True)

    def test_tap_and_hold(self):
        def row(**kw):
            base = dict(ssid='x', signal=50, security='WPA2', secured=True,
                        connected=False, known=False, enterprise=False)
            base.update(kw)
            return sp.WifiRow(**base)
        assert sp.wifi_tap(row(connected=True)) == 'details'
        assert sp.wifi_tap(row(known=True)) == 'connect'
        assert sp.wifi_tap(row(secured=False)) == 'connect'
        assert sp.wifi_tap(row()) == 'password'
        assert sp.wifi_tap(row(enterprise=True)) == 'settings'
        assert sp.wifi_hold_actions(row(connected=True, known=True)) == \
            ['disconnect', 'forget']
        assert sp.wifi_hold_actions(row(known=True)) == ['forget']
        assert sp.wifi_hold_actions(row()) == []

    def test_status_lines(self):
        r = sp.WifiRow('x', 50, 'WPA2', True, False, False, False)
        assert sp.wifi_status(r) == 'Secured'
        assert sp.wifi_status(r, 'connect') == 'Connecting…'
        assert sp.wifi_status(sp.WifiRow('x', 50, '', False, False, False,
                                         False)) == 'Open'
        assert sp.wifi_status(sp.WifiRow('x', 50, '', False, True, True,
                                         False)) == 'Connected'
        assert sp.wifi_status(sp.WifiRow('x', 50, 'WPA2', True, False, True,
                                         False)) == 'Saved'

    def test_failure_wording(self):
        assert sp.wifi_failure('Error: Secrets were required, but not '
                               'provided.') == 'Wrong password'
        assert sp.wifi_failure('Error: No network with SSID "x" found.') \
            == 'Network out of range'
        assert sp.wifi_failure('something else') == "Couldn't connect"

    def test_password_length(self):
        assert not sp.valid_wifi_password('short')
        assert sp.valid_wifi_password('8 chars!')
        assert sp.valid_wifi_password('x' * 63)
        assert not sp.valid_wifi_password('x' * 64)
        assert sp.valid_wifi_password('a' * 64)


# ------------------------------------------------------------- Bluetooth

class TestBluetoothRules:
    def test_kind_prefers_appearance_then_class_then_icon(self):
        assert sp.device_kind(appearance=(37 << 6) | 1) == 'headphones'
        assert sp.device_kind(appearance=(15 << 6) | 2) == 'mouse'
        assert sp.device_kind(cls=0x240404) == 'headphones'
        assert sp.device_kind(cls=0x5A020C) == 'phone'
        assert sp.device_kind(icon='input-keyboard') == 'keyboard'
        assert sp.device_kind(icon='audio-card') == 'speaker'
        assert sp.device_kind() == 'generic'
        assert sp.device_kind(icon='phone', appearance=(3 << 6)) == 'watch'

    def test_label_skips_addresses(self):
        assert sp.is_address_like('AA:BB:CC:DD:EE:FF')
        assert sp.is_address_like('aa-bb-cc-dd-ee-ff')
        assert not sp.is_address_like('Buds')
        assert sp.device_label(_dev(name='AA-BB-CC-DD-EE-01')) == ''
        assert sp.device_label(_dev(name='Buds', alias='My buds')) == \
            'My buds'

    def test_lists_order(self):
        devs = [_dev('01:00:00:00:00:01', 'Zed', paired=True),
                _dev('01:00:00:00:00:02', 'Alpha', paired=True,
                     connected=True),
                _dev('01:00:00:00:00:03', 'Far', rssi=-90),
                _dev('01:00:00:00:00:04', 'Near', rssi=-40),
                _dev('01:00:00:00:00:05', '01-00-00-00-00-05', rssi=-50)]
        paired, available, unnamed = sp.bt_lists(devs)
        assert [d.name for d in paired] == ['Alpha', 'Zed']
        assert [d.name for d in available] == ['Near', 'Far']
        assert len(unnamed) == 1

    def test_entries_offer_unnamed(self):
        devs = [_dev(name='01-00-00-00-00-05')]
        entries = sp.bt_entries(devs, True)
        assert ('more', 1) in entries
        assert ('note', 'No devices found') in entries
        shown = sp.bt_entries(devs, True, show_unnamed=True)
        assert ('device', devs[0]) in shown
        assert sp.more_text(1) == 'Show 1 unnamed device'
        assert sp.more_text(3) == 'Show 3 unnamed devices'
        assert sp.bt_entries([], False) == [('note', 'Bluetooth is off')]
        assert ('note', 'Searching for devices…') in \
            sp.bt_entries([], True, scanning=True)

    def test_tap_hold_and_status(self):
        on = _dev(paired=True, connected=True, battery=80)
        assert sp.bt_tap(on) == 'actions'
        assert sp.bt_tap(_dev(paired=True)) == 'connect'
        assert sp.bt_tap(_dev()) == 'pair'
        assert sp.bt_hold_actions(on) == ['disconnect', 'rename', 'forget']
        assert sp.bt_hold_actions(_dev()) == []
        assert sp.bt_status(on) == 'Connected · 80%'
        assert sp.bt_status(_dev(paired=True)) == 'Paired'
        assert sp.bt_status(_dev(name='AA:BB:CC:DD:EE:01')) == 'No name'
        assert sp.bt_status(_dev(), 'pair') == 'Pairing…'

    def test_error_wording(self):
        e = 'GDBus.Error:org.bluez.Error.'
        assert sp.bt_error('pair', e + 'AuthenticationFailed: x') == \
            'Pairing failed. Check the code'
        assert sp.bt_error('pair', e + 'AuthenticationCanceled') == \
            'Pairing canceled'
        assert sp.bt_error('connect', e + 'Failed: Host is down') == \
            'Device out of range'
        assert sp.bt_error('connect', 'Timeout was reached') == \
            'Connection timed out'
        assert sp.bt_error('pair', 'Timeout was reached') == \
            'Pairing timed out'
        assert sp.bt_error('disconnect', 'boom') == "Couldn't disconnect"
        assert sp.is_harmless(e + 'AlreadyConnected')
        assert not sp.is_harmless(e + 'Failed')

    def test_pair_prompts_and_input(self):
        p = sp.pair_prompt('RequestConfirmation', 'Buds', '1234')
        assert p.title == 'Pair with Buds?' and '001234' in p.body
        assert p.confirm and not p.entry
        assert sp.pair_prompt('RequestPinCode', 'Kb').entry == 'pin'
        assert sp.pair_prompt('RequestPasskey', 'Kb').entry == 'passkey'
        shown = sp.pair_prompt('DisplayPasskey', 'Kb', '42')
        assert not shown.confirm and '000042' in shown.body
        assert sp.valid_pair_input('pin', '0000')
        assert not sp.valid_pair_input('pin', '')
        assert not sp.valid_pair_input('pin', 'x' * 17)
        assert sp.valid_pair_input('passkey', '123456')
        assert not sp.valid_pair_input('passkey', '1234567')
        assert not sp.valid_pair_input('passkey', '12a')
        assert sp.pad_passkey(7) == '000007'


# ---------------------------------------------------------------- panels

class _Entry(_W):
    def get_text(self):
        return self.text


class _Switch(_W):
    pass


@pytest.fixture
def fake_gtk(monkeypatch):
    gtk = SimpleNamespace(**vars(_FAKE_GTK))
    gtk.Entry = _Entry
    gtk.PasswordEntry = _Entry
    gtk.Switch = _Switch
    gtk.ScrolledWindow = _W
    gtk.PolicyType = SimpleNamespace(NEVER=0, AUTOMATIC=1)
    gtk.InputPurpose = SimpleNamespace(DIGITS=2)
    monkeypatch.setattr(shade_tiles, 'Gtk', gtk)
    monkeypatch.setattr(sp, 'Gtk', gtk)
    monkeypatch.setattr(sp, '_attach_osk', lambda entry: entry.add_css_class('osk'))
    monkeypatch.setattr(sp, '_hide_osk', lambda: None)
    monkeypatch.setattr(sp, 'GLib', SimpleNamespace(
        timeout_add=lambda ms, cb: 9, source_remove=lambda s: None,
        idle_add=lambda cb, *a: cb(*a)))
    return gtk


def _make(key, **kw):
    events = SimpleNamespace(back=0, settings=0, changed=0)

    def _back():
        events.back += 1

    def _settings():
        events.settings += 1

    def _changed():
        events.changed += 1
    panel = sp.make_panel(key, on_back=_back, on_open_settings=_settings,
                          spawn=lambda target: target(),
                          post=lambda cb, *a: cb(*a), on_changed=_changed,
                          **kw)
    return panel, events


def _texts(widget):
    out = []
    for w in getattr(widget, 'children', []):
        for value in (getattr(w, 'label', None), getattr(w, 'text', None)):
            if isinstance(value, str) and value:
                out.append(value)
        out.extend(_texts(w))
        if getattr(w, 'child', None) is not None:
            out.extend(_texts(SimpleNamespace(children=[w.child])))
    return out


def _rows(panel):
    return [w for w in panel.list.children if 'qa-panel-row' in w.classes]


def _buttons(box):
    found = []
    for w in getattr(box, 'children', []):
        if 'qa-text-btn' in getattr(w, 'classes', ()):
            found.append(w)
        found.extend(_buttons(w))
    return found


def _press(box, label):
    for b in _buttons(box):
        if b.label == label:
            b.handlers['clicked'](b)
            return
    raise AssertionError(f'no {label!r} button in {[b.label for b in _buttons(box)]}')


class TestMakePanel:
    def test_only_wifi_and_bt_have_panels(self, fake_gtk):
        assert sp.make_panel('torch') is None
        assert sp.has_panel('wifi') and sp.has_panel('bt')
        for info in shade_model.CATALOG:
            assert bool(info.panel) == sp.has_panel(info.key), info.key

    def test_header_buttons(self, fake_gtk):
        panel, events = _make('wifi')
        head = panel.root.children[0]
        back, settings = (w for w in head.children
                          if 'qa-glyph-btn' in w.classes)
        back.handlers['clicked'](back)
        settings.handlers['clicked'](settings)
        assert (events.back, events.settings) == (1, 1)
        assert back.tooltip == 'Back'


class _FakeWifi:
    def __init__(self, monkeypatch, enabled=True, nets=(), saved=(),
                 connect=(True, 'Connected')):
        self.enabled = enabled
        self.nets = list(nets)
        self.saved = list(saved)
        self.connect_result = connect
        self.calls: list = []
        monkeypatch.setattr(system_settings, 'wifi_enabled',
                            lambda: self.enabled)
        monkeypatch.setattr(system_settings, 'list_wifi', self._list)
        monkeypatch.setattr(system_settings, 'saved_wifi_ssids',
                            lambda: list(self.saved))
        monkeypatch.setattr(system_settings, 'set_wifi_enabled',
                            self._power)
        monkeypatch.setattr(system_settings, 'connect_wifi', self._connect)
        monkeypatch.setattr(system_settings, 'disconnect_wifi',
                            lambda s: self._op('disconnect', s))
        monkeypatch.setattr(system_settings, 'forget_wifi',
                            lambda s: self._op('forget', s))

    def _list(self, rescan=False):
        self.calls.append(('list', rescan))
        return list(self.nets)

    def _power(self, on):
        self.calls.append(('power', on))
        self.enabled = on
        return True

    def _connect(self, ssid, password=None, security=None):
        self.calls.append(('connect', ssid, password))
        return self.connect_result

    def _op(self, name, ssid):
        self.calls.append((name, ssid))
        return True, 'ok'


class TestWifiPanel:
    def test_refresh_lists_and_rescans_once(self, fake_gtk, monkeypatch):
        fake = _FakeWifi(monkeypatch, nets=[_net('Home', 80, in_use=True),
                                            _net('Cafe', 50)],
                         saved=['Home'])
        panel, _ = _make('wifi')
        panel.refresh()
        assert ('list', False) in fake.calls and ('list', True) in fake.calls
        assert panel.switch.active
        names = _texts(panel.list)
        assert 'Connected' in names and 'Available networks' in names
        assert [r for r in _rows(panel) if 'active' in r.classes]
        panel.refresh()
        assert fake.calls.count(('list', True)) == 1

    def test_secured_tap_asks_password_then_connects(self, fake_gtk,
                                                     monkeypatch):
        fake = _FakeWifi(monkeypatch, nets=[_net('Cafe', 50)])
        panel, events = _make('wifi')
        panel.refresh()
        row = sp.wifi_rows(panel.networks)[1][0]
        panel.tap(row)
        assert panel.prompt.visible
        entry = next(w for w in panel.prompt.children
                     if isinstance(w, _Entry))
        assert 'osk' in entry.classes
        entry.text = 'short'
        _press(panel.prompt, 'Connect')
        assert panel.message.label == 'A Wi-Fi password is 8 to 63 characters'
        assert not any(c[0] == 'connect' for c in fake.calls)
        entry.text = 'long enough'
        _press(panel.prompt, 'Connect')
        assert ('connect', 'Cafe', 'long enough') in fake.calls
        assert not panel.prompt.visible
        assert events.changed == 1

    def test_wrong_password_asks_again(self, fake_gtk, monkeypatch):
        _FakeWifi(monkeypatch, nets=[_net('Cafe', 50)],
                  connect=(False, 'Error: Secrets were required'))
        panel, _ = _make('wifi')
        panel.refresh()
        panel.connect('Cafe', 'wrongpass', 'WPA2')
        assert panel.message.label == 'Wrong password'
        assert panel.prompt.visible

    def test_open_network_connects_on_tap(self, fake_gtk, monkeypatch):
        fake = _FakeWifi(monkeypatch, nets=[_net('Free', 50, security='')])
        panel, _ = _make('wifi')
        panel.refresh()
        panel.tap(sp.wifi_rows(panel.networks)[1][0])
        assert ('connect', 'Free', None) in fake.calls

    def test_hold_offers_disconnect_and_forget(self, fake_gtk, monkeypatch):
        fake = _FakeWifi(monkeypatch, nets=[_net('Home', 80, in_use=True)],
                         saved=['Home'])
        panel, _ = _make('wifi')
        panel.refresh()
        panel.hold(sp.wifi_rows(panel.networks, panel.saved)[0][0])
        assert [b.label for b in _buttons(panel.prompt)] == \
            ['Disconnect', 'Forget', 'Cancel']
        _press(panel.prompt, 'Forget')
        assert ('forget', 'Home') in fake.calls

    def test_switch_turns_wifi_off(self, fake_gtk, monkeypatch):
        fake = _FakeWifi(monkeypatch, nets=[_net('Home', 80)])
        panel, events = _make('wifi')
        panel.refresh()
        panel.switch.active = False
        panel.switch.handlers['notify::active'](panel.switch, None)
        assert ('power', False) in fake.calls
        assert events.changed == 1
        assert 'Wi-Fi is off' in _texts(panel.list)

    def test_switch_sync_does_not_toggle(self, fake_gtk, monkeypatch):
        fake = _FakeWifi(monkeypatch)
        panel, _ = _make('wifi')
        panel.set_switch(True)
        panel.switch.handlers['notify::active'](panel.switch, None)
        assert not any(c[0] == 'power' for c in fake.calls)

    def test_closed_panel_ignores_late_results(self, fake_gtk, monkeypatch):
        _FakeWifi(monkeypatch, nets=[_net('Home', 80)])
        queued = []
        panel = sp.make_panel('wifi', spawn=lambda t: t(),
                              post=lambda cb, *a: queued.append((cb, a)))
        panel.refresh()
        panel.close()
        for cb, a in queued:
            cb(*a)
        assert panel.enabled is None and _rows(panel) == []

    def test_unavailable_wifi(self, fake_gtk, monkeypatch):
        _FakeWifi(monkeypatch, enabled=None)
        panel, _ = _make('wifi')
        panel.refresh()
        assert panel.message.label == 'Wi-Fi is unavailable'
        assert not panel.switch.sensitive


class _FakeBt:
    def __init__(self, monkeypatch, devices=(), powered=True,
                 pair=None):
        self.devices = list(devices)
        self.powered = powered
        self.calls: list = []
        self.pair = pair
        monkeypatch.setattr(system_settings, 'bt_powered',
                            lambda: self.powered)
        monkeypatch.setattr(system_settings, 'list_bt_devices',
                            lambda: list(self.devices))
        monkeypatch.setattr(system_settings, 'start_bt_discovery',
                            self._scan)
        monkeypatch.setattr(system_settings, 'connect_bt_device',
                            lambda a: self._op('connect', a))
        monkeypatch.setattr(system_settings, 'disconnect_bt_device',
                            lambda a: self._op('disconnect', a))
        monkeypatch.setattr(system_settings, 'forget_bt_device',
                            lambda a: self._op('forget', a))
        monkeypatch.setattr(system_settings, 'rename_bt_device',
                            lambda a, n: self._op('rename', a, n))
        monkeypatch.setattr(system_settings, 'pair_bt_device', self._pair)

    def _scan(self, seconds, on_done):
        self.calls.append(('scan', seconds))
        self.on_done = on_done
        return True

    def _op(self, *call):
        self.calls.append(call)
        return True, 'ok'

    def _pair(self, address, ask=None):
        self.calls.append(('pair', address))
        if self.pair is not None:
            return self.pair(address, ask)
        return True, 'Paired and connected'


class TestBluetoothPanel:
    def test_refresh_lists_and_scans(self, fake_gtk, monkeypatch):
        fake = _FakeBt(monkeypatch, devices=[
            _dev('01:00:00:00:00:01', 'Buds', paired=True, connected=True,
                 battery=70),
            _dev('01:00:00:00:00:02', 'Speaker', rssi=-50)])
        panel, _ = _make('bt')
        panel.refresh()
        assert ('scan', sp.BT_SCAN_S) in fake.calls
        assert panel.scanning
        texts = _texts(panel.list)
        assert 'Paired devices' in texts and 'Connected · 70%' in texts
        fake.on_done(True)
        assert not panel.scanning

    def test_tap_connects_paired_and_pairs_new(self, fake_gtk, monkeypatch):
        paired = _dev('01:00:00:00:00:01', 'Kb', paired=True)
        new = _dev('01:00:00:00:00:02', 'Mouse')
        fake = _FakeBt(monkeypatch, devices=[paired, new])
        panel, events = _make('bt')
        panel.refresh()
        panel.tap(paired)
        panel.tap(new)
        assert ('connect', paired.address) in fake.calls
        assert ('pair', new.address) in fake.calls
        assert events.changed == 2

    def test_pairing_asks_for_passkey_inline(self, fake_gtk, monkeypatch):
        answers = []

        def _pair(address, ask):
            ask('RequestPasskey', '/dev', '', lambda ok, v=None:
                answers.append((ok, v)))
            return True, 'Paired and connected'
        _FakeBt(monkeypatch, devices=[_dev(name='Kb')], pair=_pair)
        panel, _ = _make('bt')
        panel.refresh()
        panel.ask_pairing('Kb', 'RequestPasskey', '',
                          lambda ok, v=None: answers.append((ok, v)))
        entry = next(w for w in panel.prompt.children
                     if isinstance(w, _Entry))
        entry.text = '12a'
        _press(panel.prompt, 'Pair')
        assert answers == []
        entry.text = '004242'
        _press(panel.prompt, 'Pair')
        assert answers == [(True, 4242)]
        assert not panel.prompt.visible

    def test_pairing_confirmation_cancel(self, fake_gtk, monkeypatch):
        _FakeBt(monkeypatch)
        panel, _ = _make('bt')
        answers = []
        panel.ask_pairing('Buds', 'RequestConfirmation', '123456',
                          lambda ok, v=None: answers.append(ok))
        assert any('123456' in t for t in _texts(panel.prompt))
        _press(panel.prompt, 'Cancel')
        assert answers == [False]

    def test_closed_panel_rejects_agent_questions(self, fake_gtk,
                                                  monkeypatch):
        answers = []

        def _pair(address, ask):
            ask('RequestConfirmation', '/dev', '1',
                lambda ok, v=None: answers.append(ok))
            return False, 'org.bluez.Error.AuthenticationRejected'
        _FakeBt(monkeypatch, devices=[_dev(name='Buds')], pair=_pair)
        panel, _ = _make('bt')
        panel.close()
        panel.pair(_dev(name='Buds'))
        assert answers == [False]

    def test_pair_failure_wording(self, fake_gtk, monkeypatch):
        _FakeBt(monkeypatch, devices=[_dev(name='Buds')], pair=lambda a, ask:
                (False, 'GDBus.Error:org.bluez.Error.AuthenticationFailed'))
        panel, _ = _make('bt')
        panel.refresh()
        panel.pair(_dev(name='Buds'))
        assert panel.message.label == 'Pairing failed. Check the code'

    def test_hold_rename(self, fake_gtk, monkeypatch):
        dev = _dev(name='Kb', paired=True)
        fake = _FakeBt(monkeypatch, devices=[dev])
        panel, _ = _make('bt')
        panel.refresh()
        panel.hold(dev)
        assert [b.label for b in _buttons(panel.prompt)] == \
            ['Connect', 'Rename', 'Forget', 'Cancel']
        _press(panel.prompt, 'Rename')
        entry = next(w for w in panel.prompt.children
                     if isinstance(w, _Entry))
        entry.text = 'Desk keyboard'
        _press(panel.prompt, 'Save')
        assert ('rename', dev.address, 'Desk keyboard') in fake.calls

    def test_unnamed_devices_behind_a_button(self, fake_gtk, monkeypatch):
        _FakeBt(monkeypatch, devices=[_dev(name='01-00-00-00-00-09')])
        panel, _ = _make('bt')
        panel.refresh()
        assert _rows(panel) == []
        _press(panel.list, 'Show 1 unnamed device')
        assert len(_rows(panel)) == 1

    def test_off_shows_note(self, fake_gtk, monkeypatch):
        fake = _FakeBt(monkeypatch, powered=False)
        panel, _ = _make('bt')
        panel.refresh()
        assert 'Bluetooth is off' in _texts(panel.list)
        assert not any(c[0] == 'scan' for c in fake.calls)


def test_quick_actions_opens_the_panel_in_the_sheet(fake_gtk, monkeypatch):
    """The chevron path: quick_actions puts the panel's root in the
    detail box and hides the pages; Back restores them."""
    monkeypatch.setattr(quick_actions, 'Gtk', fake_gtk)
    _FakeWifi(monkeypatch, nets=[_net('Home', 80, in_use=True)])
    import test_shade_tiles as tst
    panel = tst._panel()
    panel.expand(True)
    assert panel._show_detail_panel('wifi')
    assert panel._detail_box.visible and not panel.tier2_grid.visible
    assert panel._detail_box.children[0] is panel._detail.root
    panel._detail._back()
    assert not panel._detail_box.visible
    assert panel.tier2_grid.visible
