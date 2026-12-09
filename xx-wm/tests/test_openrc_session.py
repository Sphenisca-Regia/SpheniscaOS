# SPDX-License-Identifier: MPL-2.0
"""OpenRC hosts start the session through a PAM login (review P2).

polkit grants the helper's actions only to callers in an active logind
session. install.sh starts the session through tinydm or greetd (both
open a PAM session that Alpine's base-session hands to pam_elogind) and
installs the elogind build of polkit. The old xx-wm OpenRC script, which
started the session without PAM, is retired (2026-12): install.sh takes
an old install's copy out of the runlevel and deletes it.
"""
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).parent.parent
INSTALL_SH = REPO / 'scripts' / 'install.sh'
UNINSTALL_SH = REPO / 'scripts' / 'uninstall.sh'
RETIRED = REPO / 'launcher' / 'data' / 'openrc' / 'xx-wm'
MESON = REPO / 'launcher' / 'meson.build'
HELPER_MD = REPO / 'docs' / 'helper.md'


def _extract(names, script_path=INSTALL_SH):
    script = script_path.read_text(encoding='utf-8')
    chunks = []
    for name in names:
        match = re.search(rf'^{name}\(\) \{{(.*?)^\}}', script, re.M | re.S)
        assert match, name
        chunks.append('%s() {%s}\n' % (name, match.group(1)))
    return ''.join(chunks)


def _stub(bindir, name, body='exit 0\n'):
    path = bindir / name
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)


def _openrc_host(tmp_path, *, tinydm=False, greetd=False, elogind=True):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    log = tmp_path / 'calls.log'
    record = 'echo "$(basename "$0") $*" >> "%s"\nexit 0\n' % log
    for name in ('openrc-run', 'rc-update', 'tee', 'apk'):
        _stub(bindir, name, record)
    if tinydm:
        _stub(bindir, 'tinydm-set-session', record)
    initd = tmp_path / 'init.d'
    initd.mkdir()
    confd = tmp_path / 'conf.d'
    confd.mkdir()
    if elogind:
        (initd / 'elogind').write_text('')
    funcs = tmp_path / 'funcs.sh'
    funcs.write_text(
        _extract(['is_systemd', 'has_openrc', 'retire_openrc_script',
                  'enable_service', 'pkg_install', 'install_deps'])
        + 'greetd_detected() { return %d; }\n' % (0 if greetd else 1)
        + ''.join('%s() { :; }\n' % name for name in (
            'install_portals', 'install_media_deps', 'install_notes_deps',
            'install_auth_deps')))
    env = dict(os.environ, PATH='%s:%s' % (bindir, os.environ['PATH']),
               SUDO='', PKG='apk', XX_WM_INITD=str(initd),
               XX_WM_CONFD=str(confd),
               XX_WM_SYSTEMD_RUN_DIR=str(tmp_path / 'no-systemd'))

    def run(driver):
        proc = subprocess.run(['sh', '-c', '. "%s"; %s' % (funcs, driver)],
                              capture_output=True, text=True, env=env,
                              timeout=30, check=False)
        calls = log.read_text() if log.exists() else ''
        return proc, calls

    return run


class TestSessionStarter:
    def test_tinydm_starts_the_session(self, tmp_path):
        proc, calls = _openrc_host(tmp_path, tinydm=True)('enable_service')
        assert proc.returncode == 0, proc.stderr
        assert ('tinydm-set-session -f -s '
                '/usr/share/wayland-sessions/xx-wm.desktop') in calls
        assert 'rc-update add tinydm default' in calls
        assert 'rc-update add xx-wm default' not in calls
        assert 'rc-update del xx-wm default' in calls
        assert 'rc-update add xx-wm-helper-boot boot' in calls

    def test_greetd_starts_the_session(self, tmp_path):
        proc, calls = _openrc_host(tmp_path, greetd=True)('enable_service')
        assert proc.returncode == 0, proc.stderr
        assert 'rc-update add greetd default' in calls
        assert 'rc-update add xx-wm default' not in calls
        assert 'rc-update del xx-wm default' in calls

    def test_no_greeter_enables_nothing_and_says_so(self, tmp_path):
        proc, calls = _openrc_host(tmp_path)('enable_service')
        assert proc.returncode != 0
        assert 'rc-update add xx-wm default' not in calls
        assert 'Install greetd' in proc.stderr

    def test_elogind_is_enabled(self, tmp_path):
        _proc, calls = _openrc_host(tmp_path, greetd=True)('enable_service')
        assert 'rc-update add elogind default' in calls

    def test_elogind_skipped_when_not_installed(self, tmp_path):
        _proc, calls = _openrc_host(tmp_path, greetd=True,
                                    elogind=False)('enable_service')
        assert 'elogind' not in calls


class TestRetiredScript:
    OURS = ('#!/sbin/openrc-run\n'
            '# XX-WM shell session started straight from OpenRC: a last resort\n')

    def test_the_script_is_gone_from_the_tree_and_the_build(self):
        assert not RETIRED.exists()
        assert "'data/openrc/xx-wm'" not in MESON.read_text(encoding='utf-8')
        assert 'xx-wm.openrc' not in MESON.read_text(encoding='utf-8')
        assert 'write_openrc_conf' not in INSTALL_SH.read_text(
            encoding='utf-8')

    def test_an_old_install_is_retired(self, tmp_path):
        run = _openrc_host(tmp_path, greetd=True)
        (tmp_path / 'init.d' / 'xx-wm').write_text(self.OURS)
        (tmp_path / 'conf.d' / 'xx-wm').write_text('XX_WM_USER=user\n')
        proc, calls = run('enable_service')
        assert proc.returncode == 0, proc.stderr
        assert 'rc-update del xx-wm default' in calls
        assert not (tmp_path / 'init.d' / 'xx-wm').exists()
        assert not (tmp_path / 'conf.d' / 'xx-wm').exists()

    def test_a_foreign_xx_wm_script_is_left_alone(self, tmp_path):
        run = _openrc_host(tmp_path, greetd=True)
        foreign = tmp_path / 'init.d' / 'xx-wm'
        foreign.write_text('#!/sbin/openrc-run\n# someone else\n')
        proc, _calls = run('enable_service')
        assert proc.returncode == 0, proc.stderr
        assert foreign.exists()


    def test_uninstall_removes_only_our_old_script(self, tmp_path):
        bindir = tmp_path / 'bin'
        bindir.mkdir()
        log = tmp_path / 'calls.log'
        record = 'echo "$(basename "$0") $*" >> "%s"\nexit 0\n' % log
        for name in ('openrc-run', 'rc-update'):
            _stub(bindir, name, record)
        funcs = tmp_path / 'funcs.sh'
        funcs.write_text(
            'DRY_RUN=0\nSUDO=\n'
            + _extract(['warn', 'run', 'as_root', 'is_systemd', 'has_openrc',
                        'stop_services'], UNINSTALL_SH))
        env = dict(os.environ, PATH='%s:%s' % (bindir, os.environ['PATH']),
                   XX_WM_SYSTEMD_RUN_DIR=str(tmp_path / 'no-systemd'))
        for text, kept in ((self.OURS, False),
                           ('#!/sbin/openrc-run\n# someone else\n', True)):
            root = tmp_path / ('kept' if kept else 'ours')
            script = root / 'etc' / 'init.d' / 'xx-wm'
            script.parent.mkdir(parents=True)
            script.write_text(text)
            proc = subprocess.run(
                ['sh', '-c', 'ROOT="%s"; . "%s"; stop_services' % (root, funcs)],
                capture_output=True, text=True, env=env, timeout=30,
                check=False)
            assert proc.returncode == 0, proc.stderr
            assert script.exists() == kept
        assert 'rc-update del xx-wm default' in log.read_text()


class TestPolkitBuild:
    def test_openrc_installs_the_elogind_polkit(self, tmp_path):
        proc, calls = _openrc_host(tmp_path)('install_deps')
        assert proc.returncode == 0, proc.stderr
        assert 'apk add elogind polkit-elogind' in calls

    def test_systemd_keeps_the_plain_polkit(self, tmp_path):
        run = _openrc_host(tmp_path)
        systemd = tmp_path / 'systemd'
        systemd.mkdir()
        proc, calls = run('XX_WM_SYSTEMD_RUN_DIR="%s"; install_deps' % systemd)
        assert proc.returncode == 0, proc.stderr
        assert 'apk add polkit' in calls
        assert 'polkit-elogind' not in calls


class TestDocumented:
    def test_helper_doc_explains_and_verifies(self):
        text = HELPER_MD.read_text(encoding='utf-8')
        assert '## Sessions and polkit' in text
        section = text.split('## Sessions and polkit', 1)[1].split('\n## ', 1)[0]
        for needle in ('loginctl', 'pkcheck', 'polkit-elogind', 'tinydm',
                       'greetd'):
            assert needle in section, needle
