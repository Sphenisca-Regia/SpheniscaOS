# SPDX-License-Identifier: MPL-2.0
"""Settings › About phone shows the OS logo named by os-release's LOGO.

``settings_device.os_logo()`` reads LOGO from fake os-release files. The
About group is built on a real GTK display (a private Broadway, as the
other GTK tests do) whose icon theme is a fake hicolor theme in a temp
dir: with the icon, the logo and the OS name head the group and the OS
row goes; without it, or without LOGO, the group is exactly as before (no
placeholder image, no empty row, nothing logged).
"""
import json
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / 'launcher' / 'src'
sys.path.insert(0, str(SRC))

import settings_page  # noqa: E402  (first: section modules bind _Section)
import settings_device  # noqa: E402

# A generic icon name, not SpheniscaOS's: any OS whose theme has its LOGO.
LOGO = 'xx-test-os-logo'
OS_NAME = 'Test OS 1.0'
DETAIL_TITLES = ['Kernel', 'Uptime', 'CPU', 'Memory', 'Modem', 'IMEI',
                 'IP address']


# ------------------------------------------------------------- os_logo()


class TestOsLogo:
    def _paths(self, tmp_path, etc=None, usr=None):
        """(etc, usr) os-release paths in a fresh dir; None: no file."""
        root = tmp_path / str(len(list(tmp_path.iterdir())))
        root.mkdir()
        paths = []
        for name, text in (('etc-os-release', etc), ('usr-os-release', usr)):
            path = root / name
            if text is not None:
                path.write_text(text, encoding='utf-8')
            paths.append(str(path))
        return tuple(paths)

    def test_present(self, tmp_path):
        paths = self._paths(tmp_path, etc='ID=foo\nLOGO=foo-logo\n')
        assert settings_device.os_logo(paths) == 'foo-logo'

    def test_quoted(self, tmp_path):
        paths = self._paths(tmp_path, etc='LOGO="foo-logo"\nID=foo\n')
        assert settings_device.os_logo(paths) == 'foo-logo'
        paths = self._paths(tmp_path, etc="LOGO='foo-logo'\n")
        assert settings_device.os_logo(paths) == 'foo-logo'

    def test_missing_key(self, tmp_path):
        paths = self._paths(tmp_path, etc='ID=foo\nPRETTY_NAME="Foo"\n')
        assert settings_device.os_logo(paths) == ''

    def test_missing_files(self, tmp_path):
        assert settings_device.os_logo(self._paths(tmp_path)) == ''

    def test_empty(self, tmp_path):
        for text in ('LOGO=\n', 'LOGO=""\n', 'LOGO="  "\n', ''):
            paths = self._paths(tmp_path, etc=text)
            assert settings_device.os_logo(paths) == '', text

    def test_first_readable_file_decides(self, tmp_path):
        # os-release(5): /etc/os-release, else /usr/lib/os-release.
        paths = self._paths(tmp_path, etc='ID=foo\n', usr='LOGO=usr-logo\n')
        assert settings_device.os_logo(paths) == ''
        paths = self._paths(tmp_path, usr='LOGO=usr-logo\n')
        assert settings_device.os_logo(paths) == 'usr-logo'

    def test_the_image_os_release(self):
        image = Path(__file__).parent.parent.parent / 'scripts' / 'alarm' / \
            'os-release'
        assert settings_device.os_logo((str(image),)) == 'sphenisca-logo'

    def test_os_id_still_reads_the_first_file(self, tmp_path):
        paths = self._paths(tmp_path, etc='ID=Foo\n', usr='ID=bar\n')
        assert settings_device.os_id(paths) == 'foo'
        assert settings_device.os_id(self._paths(tmp_path)) == ''


class TestAboutWorker:
    def test_logo_is_read_on_the_worker(self, monkeypatch):
        # About reads os-release in its background work, never in _render.
        jobs = []
        monkeypatch.setattr(settings_page, '_run_bg',
                            lambda work, done: jobs.append((work, done)))
        for name, value in (('read_uptime', 60.0), ('cpu_summary', 'c'),
                            ('mem_summary', 'm'), ('read_thermal_zones', []),
                            ('net_summary', ({}, {})), ('modem_summary', {}),
                            ('os_summary', OS_NAME), ('os_logo', LOGO)):
            monkeypatch.setattr(settings_device, name,
                                lambda value=value: value)
        section = settings_page.AboutSection()
        section.refresh(object())
        assert len(jobs) == 1
        res = jobs[0][0]()
        assert res['logo'] == LOGO
        assert res['os'] == OS_NAME


# ------------------------------------------------- the About group on GTK


def _png(path: Path, size: int) -> None:
    """A plain grey size x size RGB PNG (stdlib only)."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack('>I', len(data)) + tag + data +
                struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff))

    raw = b''.join(b'\x00' + b'\x80\x80\x80' * size for _ in range(size))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' +
                     chunk(b'IHDR', struct.pack('>IIBBBBB', size, size,
                                                8, 2, 0, 0, 0)) +
                     chunk(b'IDAT', zlib.compress(raw)) +
                     chunk(b'IEND', b''))


def _theme(root: Path, icon: str) -> Path:
    """$root/share/icons/hicolor with ``icon`` at 32, 64 and 128 px."""
    hicolor = root / 'share' / 'icons' / 'hicolor'
    sizes = (32, 64, 128)
    dirs = ['%dx%d/apps' % (n, n) for n in sizes]
    lines = ['[Icon Theme]', 'Name=Hicolor', 'Directories=' + ','.join(dirs),
             '']
    for n in sizes:
        sub = '%dx%d/apps' % (n, n)
        lines += ['[%s]' % sub, 'Size=%d' % n, 'Context=Applications',
                  'Type=Threshold', '']
        _png(hicolor / sub / ('%s.png' % icon), n)
    hicolor.mkdir(parents=True, exist_ok=True)
    (hicolor / 'index.theme').write_text('\n'.join(lines), encoding='utf-8')
    return root / 'share'


_SCRIPT = r'''
import glob
import json
import logging
import os
import sys
import time

src_dir, run_dir, data_dir, cases = (sys.argv[1], sys.argv[2], sys.argv[3],
                                     json.loads(sys.argv[4]))
os.environ['GDK_BACKEND'] = 'broadway'
home = os.path.join(run_dir, 'home')
os.makedirs(home, exist_ok=True)
os.environ['HOME'] = home
os.environ['XDG_CONFIG_HOME'] = os.path.join(home, '.config')
os.environ['XDG_CACHE_HOME'] = os.path.join(home, '.cache')
os.environ['XDG_DATA_HOME'] = os.path.join(home, '.local', 'share')
# The fake theme first; the system dirs after it, as GTK needs its own
# data there (without them GTK 4.18 crashes presenting a window).
os.environ['XDG_DATA_DIRS'] = data_dir + ':/usr/local/share:/usr/share'
os.environ['XDG_RUNTIME_DIR'] = run_dir
_common = src_dir
while _common != os.path.dirname(_common) and not os.path.isdir(
        os.path.join(_common, 'common', 'xx_testing')):
    _common = os.path.dirname(_common)
sys.path.insert(0, os.path.join(_common, 'common'))
from xx_testing import broadway_display
daemon, display = broadway_display.start(run_dir=run_dir)
os.environ['BROADWAY_DISPLAY'] = display
records = []


class _Keep(logging.Handler):
    def emit(self, record):
        records.append('%s %s' % (record.levelname, record.getMessage()))


logging.getLogger().addHandler(_Keep())
logging.getLogger().setLevel(logging.DEBUG)
try:
    for _i in range(200):
        if glob.glob(os.path.join(run_dir, 'broadway*.socket')):
            break
        time.sleep(0.05)
    sys.path.insert(0, src_dir)
    import gi
    gi.require_version('Gdk', '4.0')
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gdk, GLib, Gtk
    Gtk.init()
    from types import SimpleNamespace
    import settings_page

    def pump(seconds=0.3):
        loop = GLib.MainLoop()
        GLib.timeout_add(int(seconds * 1000), loop.quit)
        loop.run()

    def walk(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from walk(child)
            child = child.get_next_sibling()

    win = SimpleNamespace(
        _get_device_name=lambda: 'Test phone',
        item_actions=SimpleNamespace(
            _show_action_menu=lambda *a, **k: None))
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    out = {}
    for case, logo in cases:
        section = settings_page.AboutSection()
        built = section.build(win)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in built:
            page.append(widget)
        window = Gtk.Window()
        window.set_default_size(360, 720)
        window.set_child(page)
        window.present()
        section._render(win, {
            'os': 'Test OS 1.0', 'logo': logo, 'kernel': '6.0',
            'uptime': '5m', 'cpu': '8 cores (aarch64)', 'mem': '4 GB',
            'thermal': {}, 'net': ({}, {}), 'modem': {}})
        pump()
        card = section._detail_box
        rows = []
        child = card.get_first_child()
        while child is not None:
            title = getattr(child, 'title_label', None)
            images = [w for w in walk(child) if isinstance(w, Gtk.Image)
                      and w.get_icon_name() == logo and logo]
            rows.append({
                'title': title.get_text() if title is not None else None,
                'subtitle': (child.subtitle_label.get_text()
                             if hasattr(child, 'subtitle_label') else None),
                'logo': [{'icon': w.get_icon_name(),
                          'px': w.get_pixel_size(),
                          'mapped': w.get_mapped()} for w in images],
                'name': (child.name_label.get_text()
                         if getattr(child, 'name_label', None) else None),
                'height': child.get_height(),
            })
            child = child.get_next_sibling()
        found = None
        if logo and theme.has_icon(logo):
            icon = theme.lookup_icon(logo, None, 64, 1,
                                     Gtk.TextDirection.LTR, 0)
            found = icon.get_file().get_path()
        out[case] = {
            'rows': rows, 'file': found,
            'card_height': card.measure(Gtk.Orientation.VERTICAL, 320)[1],
            'images': [w.get_icon_name() for w in walk(card)
                       if isinstance(w, Gtk.Image)],
        }
        window.destroy()
    out['log'] = records
    print('ABOUT ' + json.dumps(out))
finally:
    daemon.terminate()
'''


def _run(tmp_path, data_dir, cases):
    if shutil.which('gtk4-broadwayd') is None:
        pytest.skip('needs gtk4-broadwayd')
    pytest.importorskip('gi')
    run_dir = tmp_path / 'run'
    run_dir.mkdir()
    script = tmp_path / 'about_logo.py'
    script.write_text(_SCRIPT, encoding='utf-8')
    cmd = [sys.executable, str(script), str(SRC), str(run_dir),
           str(data_dir), json.dumps(cases)]
    if shutil.which('dbus-run-session'):
        cmd = ['dbus-run-session', '--'] + cmd
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                          check=False)
    lines = [line for line in proc.stdout.splitlines()
             if line.startswith('ABOUT ')]
    assert lines, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    # Nothing about the logo reaches stderr (GTK's "icon not present"
    # warnings) or the shell's log.
    for line in proc.stderr.splitlines():
        assert LOGO not in line and 'image-missing' not in line, line
    result = json.loads(lines[-1][len('ABOUT '):])
    assert result.pop('log') == []
    return result


class TestAboutLogoOnGtk:
    def test_theme_with_the_icon_shows_it(self, tmp_path):
        data_dir = _theme(tmp_path / 'with', LOGO)
        result = _run(tmp_path, data_dir, [['shown', LOGO]])['shown']
        head, *rest = result['rows']
        # The logo heads the group, from the fake theme, at LOGO_PX...
        assert head['title'] is None
        assert head['logo'] == [{'icon': LOGO, 'px': 64, 'mapped': True}]
        assert result['file'] == str(
            data_dir / 'icons' / 'hicolor' / '64x64' / 'apps' /
            ('%s.png' % LOGO))
        # ...with the OS name under it, so there is no OS row.
        assert head['name'] == OS_NAME
        assert [row['title'] for row in rest] == (
            ['Version', 'Device'] + DETAIL_TITLES)
        assert head['height'] >= 64
        assert result['images'].count(LOGO) == 1

    def test_theme_without_the_icon_or_no_logo_shows_nothing(self,
                                                              tmp_path):
        data_dir = _theme(tmp_path / 'without', 'some-other-logo')
        result = _run(tmp_path, data_dir,
                      [['lacks', LOGO], ['no-logo', '']])
        lacks, no_logo = result['lacks'], result['no-logo']
        for case in (lacks, no_logo):
            titles = [row['title'] for row in case['rows']]
            # The group starts at Version as before: no logo row, no
            # empty row, no placeholder; the OS row keeps the name.
            assert titles == ['Version', 'Device', 'OS'] + DETAIL_TITLES
            assert all(row['logo'] == [] for row in case['rows'])
            assert case['rows'][2]['subtitle'] == OS_NAME
            assert LOGO not in case['images']
            assert 'image-missing' not in case['images']
            assert case['file'] is None
        # No gap: a LOGO the theme lacks lays out exactly like no LOGO.
        assert lacks['card_height'] == no_logo['card_height']
        assert [row['height'] for row in lacks['rows']] == [
            row['height'] for row in no_logo['rows']]
