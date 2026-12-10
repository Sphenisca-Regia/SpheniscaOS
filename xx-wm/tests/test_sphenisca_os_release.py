# SPDX-License-Identifier: MPL-2.0
"""SpheniscaOS's os-release (scripts/alarm/os-release) and how the image
keeps it across pacman upgrades (docs/alarm-base.md 4.1.1).

These tests check five things:
- the file is valid os-release(5) and says SpheniscaOS;
- the shell's settings_device reads it as ID=sphenisca;
- make-rootfs.sh installs it with the /etc link and the fallback hook;
- the phone's pacman.conf keeps pacman off it;
- a real pacman run in a private temporary root keeps it. That last test is
  skipped where pacman or an unprivileged user namespace is missing.
"""
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ALARM = REPO / 'scripts' / 'alarm'
OS_RELEASE = ALARM / 'os-release'
HOOK = ALARM / '90-sphenisca-os-release.hook'
MAKE_ROOTFS = ALARM / 'make-rootfs.sh'
KEPT = ('usr/lib/os-release', 'etc/os-release')


def parse(text: str) -> dict[str, str]:
    """os-release(5): newline-separated KEY=value, shell-quoted; '#' lines
    and blank lines are comments. Raises on anything else."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, raw = line.partition('=')
        assert sep and re.fullmatch(r'[A-Z][A-Z0-9_]*', key), f'not KEY=value: {line!r}'
        words = shlex.split(raw)
        assert len(words) == 1, f'{key}: one value, quoted if it has spaces: {raw!r}'
        assert key not in fields, f'{key} twice'
        fields[key] = words[0]
    return fields


def heredoc(target: str) -> str:
    text = MAKE_ROOTFS.read_text()
    m = re.search(r'cat >"\$ROOT/' + re.escape(target) + r'" <<EOF\n(.*?)\nEOF\n', text, re.S)
    assert m, f'{target} heredoc not found in make-rootfs.sh'
    return m.group(1)


def options_lines(conf: str, key: str) -> list[str]:
    options = conf.split('[options]', 1)[1].split('\n[', 1)[0]
    return re.findall(rf'^{key} = (.+)$', options, re.M)


# --- the file -------------------------------------------------------------------

class TestFile:
    def test_parses_as_os_release(self):
        parse(OS_RELEASE.read_text())

    def test_says_sphenisca(self):
        f = parse(OS_RELEASE.read_text())
        assert f['ID'] == 'sphenisca'
        assert f['NAME'] == 'SpheniscaOS'
        assert f['PRETTY_NAME'] == 'SpheniscaOS'
        assert f['ID_LIKE'].split() == ['archarm', 'arch']
        assert f['HOME_URL'] == 'https://spheniscaregia.com'
        assert f['BUILD_ID'] == 'rolling'

    def test_ids_are_os_release_ids(self):
        # os-release(5): ID and ID_LIKE words are lower case a-z, 0-9, ".", "_", "-".
        f = parse(OS_RELEASE.read_text())
        for word in [f['ID'], *f['ID_LIKE'].split()]:
            assert re.fullmatch(r'[a-z0-9._-]+', word), word

    def test_ansi_color_is_a_24_bit_sgr(self):
        m = re.fullmatch(r'38;2;(\d+);(\d+);(\d+)', parse(OS_RELEASE.read_text())['ANSI_COLOR'])
        assert m and all(0 <= int(c) <= 255 for c in m.groups())

    def test_ansi_color_is_the_default_theme_accent(self):
        from xx_ui import theme
        accent = theme.THEME_PRESETS[theme.DEFAULT_PRESET].accent.lstrip('#')
        rgb = ';'.join(str(int(accent[i:i + 2], 16)) for i in (0, 2, 4))
        assert parse(OS_RELEASE.read_text())['ANSI_COLOR'] == f'38;2;{rgb}'

    def test_no_version_or_logo_we_do_not_have(self):
        f = parse(OS_RELEASE.read_text())
        for key in ('VERSION', 'VERSION_ID', 'VERSION_CODENAME', 'IMAGE_VERSION', 'LOGO'):
            assert key not in f, key


# --- the shell reads it ---------------------------------------------------------------

class TestShellReadsIt:
    def _image(self, tmp_path):
        """The image's layout: /usr/lib/os-release, /etc/os-release -> ../usr/lib/os-release."""
        usr = tmp_path / 'usr' / 'lib' / 'os-release'
        usr.parent.mkdir(parents=True)
        shutil.copyfile(OS_RELEASE, usr)
        etc = tmp_path / 'etc' / 'os-release'
        etc.parent.mkdir()
        etc.symlink_to('../usr/lib/os-release')
        return str(etc), str(usr)

    def test_os_id_through_the_etc_link(self, tmp_path):
        import settings_device
        paths = self._image(tmp_path)
        assert settings_device.os_id(paths) == 'sphenisca'
        assert settings_device.is_sphenisca(paths)

    def test_os_id_from_usr_lib_alone(self, tmp_path):
        import settings_device
        _etc, usr = self._image(tmp_path)
        assert settings_device.os_id((str(tmp_path / 'missing'), usr)) == 'sphenisca'

    def test_about_shows_spheniscaos(self, tmp_path):
        import settings_device
        etc, _usr = self._image(tmp_path)
        assert settings_device.os_summary(etc) == 'SpheniscaOS'

    def test_the_shell_constant_matches(self):
        import settings_device
        assert parse(OS_RELEASE.read_text())['ID'] == settings_device.SPHENISCA_ID


# --- the image --------------------------------------------------------------------------

class TestImage:
    def test_pacman_conf_keeps_pacman_off_both_paths(self):
        conf = heredoc('etc/pacman.conf')
        for key in ('NoUpgrade', 'NoExtract'):
            listed = [p for line in options_lines(conf, key) for p in line.split()]
            assert set(KEPT) <= set(listed), (key, listed)

    def test_make_rootfs_installs_it(self):
        text = MAKE_ROOTFS.read_text()
        assert 'osr=/xxos/scripts/alarm/os-release' in text
        assert 'install -Dm644 "$osr" "$ROOT/usr/lib/os-release"' in text
        assert 'install -Dm644 "$osr" "$ROOT/usr/share/sphenisca/os-release"' in text
        assert 'ln -sfn ../usr/lib/os-release "$ROOT/etc/os-release"' in text
        assert ('install -Dm644 /xxos/scripts/alarm/90-sphenisca-os-release.hook \\\n'
                '    "$ROOT/etc/pacman.d/hooks/90-sphenisca-os-release.hook"') in text

    def test_make_rootfs_paths_exist_in_the_tree(self):
        # The tool root mounts the source tree at /xxos.
        for p in re.findall(r'/xxos/(scripts/alarm/[\w.-]+)', MAKE_ROOTFS.read_text()):
            assert (REPO / p).is_file(), p

    def test_build_stops_on_a_wrong_os_release(self):
        text = MAKE_ROOTFS.read_text()
        assert re.search(r"grep -qx 'ID=sphenisca' \"\$ROOT/etc/os-release\" \|\| die", text)
        assert "grep -qx 'NoExtract = usr/lib/os-release etc/os-release'" in text

    def test_installed_after_pacman_and_before_the_tarball(self):
        text = MAKE_ROOTFS.read_text()
        install = text.index('install -Dm644 "$osr" "$ROOT/usr/lib/os-release"')
        assert text.index('--noscriptlet -Sy $pkgs') < install < text.index('# --- 6. Tarball')


class TestHook:
    def _sections(self):
        sections: dict[str, list[tuple[str, str]]] = {}
        current = None
        for line in HOOK.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('['):
                current = line.strip('[]')
                sections[current] = []
                continue
            key, _, value = line.partition('=')
            assert current, line
            sections[current].append((key.strip(), value.strip()))
        return sections

    def test_shape(self):
        s = self._sections()
        assert list(s) == ['Trigger', 'Action']
        trig = s['Trigger']
        assert ('Type', 'Path') in trig
        assert ('Target', 'usr/lib/os-release') in trig
        assert {v for k, v in trig if k == 'Operation'} == {'Install', 'Upgrade', 'Remove'}

    def test_runs_after_and_never_aborts(self):
        action = dict(self._sections()['Action'])
        assert action['When'] == 'PostTransaction'
        assert 'AbortOnFail' not in action and 'NeedsTargets' not in action

    def test_copies_the_unowned_copy_back(self):
        exec_ = dict(self._sections()['Action'])['Exec'].split()
        assert exec_ == ['/usr/bin/install', '-m644',
                         '/usr/share/sphenisca/os-release', '/usr/lib/os-release']


# --- real pacman, in a private temporary root -------------------------------------------

def _pkg(tmp: Path, version: str) -> Path:
    """A package named filesystem that owns usr/lib/os-release, like ALARM's."""
    src = tmp / f'src-{version}'
    (src / 'usr' / 'lib').mkdir(parents=True)
    (src / 'usr' / 'lib' / 'os-release').write_text(f'NAME="Arch Linux ARM"\nID=archarm\n# {version}\n')
    (src / '.PKGINFO').write_text(
        'pkgname = filesystem\npkgbase = filesystem\n'
        f'pkgver = {version}-1\npkgdesc = test\nbuilddate = 0\npackager = test\n'
        'size = 64\narch = any\n')
    out = tmp / f'filesystem-{version}-1-any.pkg.tar.zst'
    subprocess.run(['bsdtar', '--zstd', '-cf', str(out), '-C', str(src),
                    '.PKGINFO', 'usr'], check=True, timeout=30)
    return out


def _pacman_ok() -> str:
    for tool in ('pacman', 'bsdtar', 'unshare'):
        if not shutil.which(tool):
            return f'{tool} not found'
    r = subprocess.run(['unshare', '--map-root-user', 'true'], capture_output=True, timeout=10,
                       check=False)
    if r.returncode:
        return 'no unprivileged user namespace'
    return ''


class _Root:
    """pacman with every path in tmp: root, db, cache, gpg, hooks, log and
    config. As root of a user namespace only; never the real /etc or /var."""

    def __init__(self, tmp: Path, extra_options: list[str]):
        self.tmp = tmp
        self.root = tmp / 'root'
        for d in ('root/var/lib/pacman', 'cache', 'gnupg', 'hooks'):
            (tmp / d).mkdir(parents=True, exist_ok=True)
        (tmp / 'pacman.conf').write_text('\n'.join([
            '[options]', 'Architecture = auto', f'HookDir = {tmp}/hooks/',
            'SigLevel = Never', 'LocalFileSigLevel = Never', 'DisableSandbox',
            *extra_options, '']))

    def u(self, pkg: Path) -> None:
        r = subprocess.run(
            ['unshare', '--map-root-user', 'pacman', '--config', str(self.tmp / 'pacman.conf'),
             '--root', str(self.root), '--dbpath', str(self.root / 'var/lib/pacman'),
             '--cachedir', str(self.tmp / 'cache'), '--gpgdir', str(self.tmp / 'gnupg'),
             '--hookdir', str(self.tmp / 'hooks'), '--logfile', str(self.tmp / 'pacman.log'),
             '--noconfirm', '--noprogressbar', '-U', str(pkg)],
            capture_output=True, text=True, timeout=60, check=False,
            env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'})
        assert r.returncode == 0, r.stdout + r.stderr

    @property
    def os_release(self) -> Path:
        return self.root / 'usr' / 'lib' / 'os-release'


@pytest.mark.skipif(bool(_pacman_ok()), reason=_pacman_ok() or 'ok')
class TestRealPacman:
    """Install filesystem 1, put our os-release over it as make-rootfs.sh
    does, upgrade to filesystem 2 (and reinstall it) under the given
    options, and see what is left at usr/lib/os-release."""

    def _run(self, tmp_path, options):
        r = _Root(tmp_path, options)
        v1, v2 = _pkg(tmp_path, '1'), _pkg(tmp_path, '2')
        r.u(v1)
        shutil.copyfile(OS_RELEASE, r.os_release)
        (r.root / 'etc').mkdir(exist_ok=True)
        (r.root / 'etc' / 'os-release').symlink_to('../usr/lib/os-release')
        r.u(v2)
        r.u(v2)  # a reinstall (pacman -S filesystem) too
        return r

    def test_the_image_options_keep_it(self, tmp_path):
        conf = heredoc('etc/pacman.conf')
        options = [f'{k} = {v}' for k in ('NoUpgrade', 'NoExtract') for v in options_lines(conf, k)]
        r = self._run(tmp_path, options)
        assert r.os_release.read_text() == OS_RELEASE.read_text()
        assert not r.os_release.with_name('os-release.pacnew').exists()
        import settings_device
        assert settings_device.is_sphenisca((str(r.root / 'etc' / 'os-release'),))

    def test_without_them_the_upgrade_reverts_it(self, tmp_path):
        r = self._run(tmp_path, [])
        assert 'ID=archarm' in r.os_release.read_text()

    def test_noextract_alone_deletes_it(self, tmp_path):
        r = self._run(tmp_path, ['NoExtract = ' + ' '.join(KEPT)])
        assert not r.os_release.exists()

    def test_noupgrade_alone_keeps_it_but_leaves_a_pacnew(self, tmp_path):
        r = self._run(tmp_path, ['NoUpgrade = ' + ' '.join(KEPT)])
        assert r.os_release.read_text() == OS_RELEASE.read_text()
        assert r.os_release.with_name('os-release.pacnew').exists()

    @pytest.mark.skipif(not shutil.which('ldd') or not Path('/usr/bin/install').is_file(),
                        reason='no ldd or /usr/bin/install to copy into the root')
    @pytest.mark.parametrize('image_options', [False, True])
    def test_the_hook_puts_it_back(self, tmp_path, image_options):
        """The fallback: without the pacman.conf lines (a lost merge) the
        hook restores ours after the upgrade; with them it changes nothing.
        pacman runs the hook chrooted into the temporary root, so the host's
        install(1) and its libraries are copied in."""
        conf = heredoc('etc/pacman.conf')
        options = [f'{k} = {v}' for k in ('NoUpgrade', 'NoExtract')
                   for v in options_lines(conf, k)] if image_options else []
        r = _Root(tmp_path, options)
        shutil.copyfile(HOOK, tmp_path / 'hooks' / HOOK.name)
        libs = re.findall(r'(/\S+)', subprocess.run(
            ['ldd', '/usr/bin/install'], capture_output=True, text=True, timeout=10,
            check=True).stdout)
        for f in ['/usr/bin/install', *libs]:
            dest = r.root / f.lstrip('/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
        for d in ('lib', 'lib64'):
            if Path('/' + d).is_symlink() and not (r.root / d).exists():
                (r.root / d).symlink_to(Path('/' + d).readlink())
        v1, v2 = _pkg(tmp_path, '1'), _pkg(tmp_path, '2')
        r.u(v1)
        shutil.copyfile(OS_RELEASE, r.os_release)
        kept = r.root / 'usr' / 'share' / 'sphenisca' / 'os-release'
        kept.parent.mkdir(parents=True)
        shutil.copyfile(OS_RELEASE, kept)
        r.u(v2)
        r.u(v2)
        assert r.os_release.read_text() == OS_RELEASE.read_text()
        assert "running '90-sphenisca-os-release.hook'" in (tmp_path / 'pacman.log').read_text()
