# SPDX-License-Identifier: MPL-2.0
"""The system update notice and "Update now" on SpheniscaOS (ID=sphenisca)
and elsewhere.

SpheniscaOS's pacman.conf lists only our signed snapshot repository, so the
shell's daily count there is a tested update: the notice says "System update
ready", and "Update now" runs pacman against that pacman.conf in a terminal,
never the owner's update-system.sh. Other systems keep "Updates available".
Nothing here runs a package manager or a terminal: subprocess.Popen and the
terminal probe are stand-ins."""
import re
import shlex
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MAKE_ROOTFS = REPO / 'scripts' / 'alarm' / 'make-rootfs.sh'


@pytest.fixture
def os_is(monkeypatch):
    """os_is(True) makes the shell see SpheniscaOS, os_is(False) another
    system, whatever the test machine's os-release says."""
    import settings_device

    def set_os(sphenisca: bool) -> None:
        monkeypatch.setattr(settings_device, 'is_sphenisca',
                            lambda *a, **k: sphenisca)
    return set_os


# --- os-release ------------------------------------------------------------

class TestOsRelease:
    def _paths(self, tmp_path, etc=None, usr=None):
        paths = (tmp_path / 'etc-os-release', tmp_path / 'usr-os-release')
        for path, text in zip(paths, (etc, usr), strict=True):
            if text is not None:
                path.write_text(text)
        return tuple(str(p) for p in paths)

    @pytest.mark.parametrize('line', ['ID=sphenisca', 'ID="sphenisca"',
                                      "ID='sphenisca'", 'ID=Sphenisca'])
    def test_sphenisca(self, tmp_path, line):
        import settings_device
        paths = self._paths(tmp_path, etc=f'NAME="SpheniscaOS"\n{line}\n')
        assert settings_device.os_id(paths) == 'sphenisca'
        assert settings_device.is_sphenisca(paths)

    @pytest.mark.parametrize('text', ['ID=archarm\n', 'ID=arch\nID_LIKE=sphenisca\n',
                                      'NAME=sphenisca\n', 'VARIANT_ID=sphenisca\n', ''])
    def test_not_sphenisca(self, tmp_path, text):
        import settings_device
        assert not settings_device.is_sphenisca(self._paths(tmp_path, etc=text))

    def test_usr_lib_when_etc_is_missing(self, tmp_path):
        import settings_device
        paths = self._paths(tmp_path, usr='ID=sphenisca\n')
        assert settings_device.is_sphenisca(paths)

    def test_etc_decides_when_present(self, tmp_path):
        import settings_device
        paths = self._paths(tmp_path, etc='ID=archarm\n', usr='ID=sphenisca\n')
        assert settings_device.os_id(paths) == 'archarm'
        assert not settings_device.is_sphenisca(paths)

    def test_no_file(self, tmp_path):
        import settings_device
        assert settings_device.os_id(self._paths(tmp_path)) == ''

    def test_pretty_name_unchanged(self):
        import settings_device
        assert settings_device.parse_os_release(
            'ID=sphenisca\nPRETTY_NAME="SpheniscaOS"\n') == 'SpheniscaOS'
        assert settings_device.parse_os_release('ID=x\n') == 'Unknown'


# --- the notice ----------------------------------------------------------------

class _Shade:
    def __init__(self):
        self.posted: list = []

    def add_notification(self, nid, app, title, body, actions=None):
        self.posted.append((nid, app, title, body, [a[0] for a in actions or []]))


def _notice_self():
    shade = _Shade()
    statuses: list = []
    win = types.SimpleNamespace(
        _ensure_shade=lambda: shade,
        _on_update_now=lambda *_a: None,
        _snooze_updates=lambda *_a: None,
    )
    self = types.SimpleNamespace(_win=win, _update_status_text=statuses.append)
    return self, shade, statuses


class TestNotice:
    def test_texts(self):
        import update_checker
        assert update_checker.update_notice(12, True) == (
            'System update ready',
            'A tested system update is ready to install (12 packages).',
            'System update ready — see notifications.')
        assert update_checker.update_notice(1, True)[1] == \
            'A tested system update is ready to install (1 package).'
        assert update_checker.update_notice(12, False) == (
            'Updates available', '12 packages can be updated.',
            '12 updates available — see notifications.')
        assert update_checker.update_notice(1, False)[:2] == (
            'Updates available', '1 package can be updated.')


# --- the Settings rows ---------------------------------------------------------------

class TestUpdateRows:
    """Settings > Software update: 'Update now' and 'Open in terminal'
    say what they run. On SpheniscaOS that is pacman against our own
    repository, never Flatpaks or the update script."""

    def test_texts(self):
        import update_checker
        assert update_checker.update_row_subtitles(True) == (
            'Tested system update from SpheniscaOS', 'Run pacman in a terminal')
        assert update_checker.update_row_subtitles(False) == (
            'System and Flatpak updates', 'Run the update script')

    def test_sphenisca_says_nothing_of_flatpaks_or_the_script(self):
        import update_checker
        text = ' '.join(update_checker.update_row_subtitles(True)).lower()
        assert 'flatpak' not in text and 'script' not in text

    def _built_rows(self, monkeypatch):
        import settings_page
        rows: dict = {}

        class _Row:
            def __init__(self, title, subtitle):
                self.title, self.subtitle = title, subtitle
                self.subtitle_label = object()

        def nav_row(title, subtitle='', on_activate=None):
            rows[title] = subtitle
            return _Row(title, subtitle)

        ui = types.SimpleNamespace(
            nav_row=nav_row,
            row=lambda title, subtitle='', *a, **k: _Row(title, subtitle),
            action_row=lambda title, label, cb, subtitle='': _Row(title, subtitle),
            group=lambda caption, *a, **k: [caption, object()])
        monkeypatch.setattr(settings_page, 'ui', ui)
        monkeypatch.setattr(settings_page.SystemSection, 'refresh', lambda self, win: None)
        settings_page.SystemSection().build(types.SimpleNamespace())
        return rows

    def test_sphenisca_rows(self, monkeypatch, os_is):
        os_is(True)
        rows = self._built_rows(monkeypatch)
        assert rows['Update now'] == 'Tested system update from SpheniscaOS'
        assert rows['Open in terminal'] == 'Run pacman in a terminal'

    def test_other_systems_unchanged(self, monkeypatch, os_is):
        os_is(False)
        rows = self._built_rows(monkeypatch)
        assert rows['Update now'] == 'System and Flatpak updates'
        assert rows['Open in terminal'] == 'Run the update script'

    def test_sphenisca_posts_system_update_ready(self, os_is):
        import settings_page
        os_is(True)
        self, shade, statuses = _notice_self()
        settings_page.SettingsPage._on_updates_available(self, 3)
        assert shade.posted == [(settings_page._UPDATE_NOTIF_ID, 'System',
                                 'System update ready',
                                 'A tested system update is ready to install (3 packages).',
                                 ['Update now', 'Snooze 1 week'])]
        assert statuses == ['System update ready — see notifications.']

    def test_other_systems_keep_updates_available(self, os_is):
        import settings_page
        os_is(False)
        self, shade, statuses = _notice_self()
        settings_page.SettingsPage._on_updates_available(self, 3)
        assert shade.posted == [(settings_page._UPDATE_NOTIF_ID, 'System',
                                 'Updates available', '3 packages can be updated.',
                                 ['Update now', 'Snooze 1 week'])]
        assert statuses == ['3 updates available — see notifications.']


class TestManualCheck:
    """The Check button adds Flatpaks to the count. On SpheniscaOS the
    notice is the tested system update, so only the repository counts."""

    def _counted(self, repo, flatpak):
        import settings_page
        noticed: list = []
        statuses: list = []
        self = types.SimpleNamespace(
            _win=types.SimpleNamespace(_on_updates_available=noticed.append),
            _update_status_text=statuses.append,
            _on_xx_checked=lambda _xx: None,
        )
        settings_page.SettingsPage._on_counted(self, (repo, flatpak, None))
        return noticed, statuses

    def test_sphenisca_counts_the_repository_only(self, os_is):
        os_is(True)
        noticed, statuses = self._counted(2, 3)
        assert noticed == [2]
        assert statuses == ['5 updates available (2 packages, 3 Flatpaks).']

    def test_sphenisca_flatpaks_alone_are_no_system_update(self, os_is):
        os_is(True)
        noticed, statuses = self._counted(0, 3)
        assert noticed == []
        assert statuses == ['3 updates available (3 Flatpaks).']

    def test_other_systems_count_both(self, os_is):
        os_is(False)
        noticed, _ = self._counted(2, 3)
        assert noticed == [5]


# --- "Update now" ----------------------------------------------------------------

def _route_self(monkeypatch, owner_script='/home/u/update-system.sh'):
    import settings_updates
    import system_settings
    calls: dict = {}
    monkeypatch.setattr(settings_updates, 'owner_script_path', lambda _s: owner_script)
    monkeypatch.setattr(system_settings, 'detect_backend', lambda: 'pacman')
    self = types.SimpleNamespace(
        _win=types.SimpleNamespace(config=types.SimpleNamespace(update_script='~/u.sh')),
        _confirm_owner_update=lambda _a, s: calls.setdefault('owner', s),
        _confirm_native_update=lambda _a: calls.setdefault('native', True),
        _confirm_terminal_update=lambda _a: calls.setdefault('terminal', True),
        _execute_sphenisca_update=lambda: calls.setdefault('sphenisca', True),
    )
    self._win._on_update_clicked = lambda _a: calls.setdefault('clicked', True)
    self._win._show_status = lambda text: calls.setdefault('status', text)
    return self, calls


class TestUpdateNowRouting:
    def test_sphenisca_never_runs_the_owner_script(self, monkeypatch, os_is):
        import settings_page
        os_is(True)
        self, calls = _route_self(monkeypatch)
        settings_page.SettingsPage._on_update_now(self, object())
        assert calls == {'terminal': True}

    def test_other_systems_keep_the_owner_script(self, monkeypatch, os_is):
        import settings_page
        os_is(False)
        self, calls = _route_self(monkeypatch)
        settings_page.SettingsPage._on_update_now(self, object())
        assert calls == {'owner': '/home/u/update-system.sh'}

    def test_sphenisca_terminal_path_runs_pacman(self, monkeypatch, os_is, tmp_path):
        import settings_page
        os_is(True)
        self, calls = _route_self(monkeypatch)
        # Even with a script at the configured path.
        script = tmp_path / 'u.sh'
        script.write_text('#!/bin/sh\n')
        self._win.config.update_script = str(script)
        settings_page.SettingsPage._on_update_clicked(self, None)
        assert calls == {'sphenisca': True}

    def test_other_pacman_systems_without_the_script(self, monkeypatch, os_is):
        import settings_page
        os_is(False)
        self, calls = _route_self(monkeypatch, owner_script=None)
        self._win.config.update_script = '/nonexistent/update-system.sh'
        settings_page.SettingsPage._on_update_clicked(self, None)
        assert calls == {'status': 'Update script not found: /nonexistent/update-system.sh'}


class TestSpheniscaUpdate:
    @pytest.fixture
    def run(self, monkeypatch):
        """Run _execute_sphenisca_update with `present` terminals and the
        battery state `power`; returns (opened argvs, status lines)."""
        import settings_page
        import system_settings
        import update_checker

        def go(present=('bash', 'foot'), power=(True, 'AC power connected.')):
            opened: list = []
            statuses: list = []
            monkeypatch.setattr(system_settings, 'power_for_update', lambda: power)
            monkeypatch.setattr(update_checker.shutil, 'which',
                                lambda b: f'/usr/bin/{b}' if b in present else None)
            monkeypatch.setattr('subprocess.Popen',
                                lambda argv, **_k: opened.append(argv) or types.SimpleNamespace())
            self = types.SimpleNamespace(_update_status_text=statuses.append)
            settings_page.SettingsPage._execute_sphenisca_update(self)
            return opened, statuses
        return go

    def test_pacman_against_the_system_pacman_conf(self):
        import update_checker
        assert shlex.split(update_checker.SPHENISCA_UPDATE_CMD) == \
            ['sudo', 'pacman', '--config', '/etc/pacman.conf', '-Syu']

    def test_opens_pacman_in_foot(self, run):
        opened, statuses = run()
        assert len(opened) == 1
        argv = opened[0]
        assert argv[:3] == ['foot', 'bash', '-c']
        cmd = argv[3]
        assert cmd.startswith('sudo pacman --config /etc/pacman.conf -Syu; ')
        # Only our repository: no owner script, no app updater, no mirror
        # refresh, and pacman still asks before it installs.
        for word in ('update-system.sh', 'xx-apps-update', 'reflector',
                     'mirrorlist', '--noconfirm', 'paru', 'yay', 'flatpak'):
            assert word not in cmd, word
        assert statuses == ['System update running in terminal.']

    def test_low_battery_cancels(self, run):
        opened, statuses = run(power=(False, 'Battery at 12% — plug in or charge to 30%.'))
        assert opened == []
        assert statuses == ['Update cancelled: Battery at 12% — plug in or charge to 30%.']

    def test_no_terminal(self, run):
        opened, statuses = run(present=('bash',))
        assert opened == []
        assert statuses == ['No terminal to run the system update in (foot, kgx).']


def test_the_phone_pacman_conf_has_only_our_repository():
    """What makes the count a tested update: make-rootfs.sh writes the
    phone's pacman.conf with one repository, ours, and no mirror list."""
    text = MAKE_ROOTFS.read_text()
    m = re.search(r'cat >"\$ROOT/etc/pacman.conf" <<EOF\n(.*?)\nEOF\n', text, re.S)
    assert m, 'pacman.conf heredoc not found in make-rootfs.sh'
    conf = m.group(1)
    sections = re.findall(r'^\[([^\]]+)\]$', conf, re.M)
    assert sections == ['options', '$REPO_NAME'], sections
    assert 'Include' not in conf and 'mirrorlist' not in conf
    assert re.search(r'^SigLevel = Required DatabaseRequired$', conf, re.M)
