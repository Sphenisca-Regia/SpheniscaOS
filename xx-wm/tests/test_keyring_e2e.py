# SPDX-License-Identifier: MPL-2.0
"""The keyring wrap end to end: the real ``xx-keyring`` binary asks the
real helper object (``HelperService`` with its real ``PinStore`` and
``PepperStore`` on temp dirs) over a private dbus-daemon, and hands the
master to a fake oo7 PAM socket.

This is the check that the crate's own D-Bus code (xx-wm/keyring/src/
dbus.rs) speaks to a real dbus-daemon and to GLib's marshalling, which the
crate's tests (a fake bus built on the same code) cannot show.

Needs dbus-daemon, Gio and a built binary in ``XX_KEYRING_BIN``; skipped
otherwise. Nothing here touches the system bus, /var/lib or a session.
"""
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'launcher' / 'helper'))
sys.path.insert(0, str(ROOT / 'tests'))

import xx_wm_helper as helper  # noqa: E402

BIN = os.environ.get('XX_KEYRING_BIN', '')
RUN_TIMEOUT = 30.0

pytestmark = pytest.mark.skipif(
    not (BIN and os.access(BIN, os.X_OK) and shutil.which('dbus-daemon')),
    reason='needs XX_KEYRING_BIN (a built xx-keyring) and dbus-daemon')

BUS_CONF = """<!DOCTYPE busconfig PUBLIC
 "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={path}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""


class FakeOo7:
    """Accepts PAM-socket requests and records the secret of each; always
    answers (true, "") the way oo7 0.7.1 does."""

    def __init__(self, path):
        self.secrets = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(4)
        self.sock.settimeout(0.1)
        self.stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(5)
                size = struct.unpack('<I', self._exact(conn, 4))[0]
                body = self._exact(conn, size)
                # (ysayay) under 256 bytes ends with two one-byte framing
                # offsets; the new secret (64 hex digits) sits before them.
                self.secrets.append(body[-2 - 64:-2])
                conn.sendall(bytes([2, 0, 0, 0, 1, 0]))

    @staticmethod
    def _exact(conn, n):
        buf = b''
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise OSError('closed')
            buf += chunk
        return buf

    def close(self):
        self.stop = True
        self.thread.join(5)
        self.sock.close()


@pytest.fixture()
def phone(tmp_path):
    Gio = pytest.importorskip('gi.repository.Gio')
    import private_dbus
    short = Path(tempfile.mkdtemp(prefix='xxk'))
    conf = short / 'bus.conf'
    conf.write_text(BUS_CONF.format(path=short / 'bus'))
    proc, address = private_dbus.start([f'--config-file={conf}'])
    conn = None
    service = None
    oo7 = None
    try:
        flags = (Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                 | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)
        conn = Gio.DBusConnection.new_for_address_sync(
            address, flags, None, None)

        def no_polkit(*_a, **_k):
            raise AssertionError('keyring methods must not use polkit')

        pins = helper.PinStore(root=str(tmp_path / 'pin'), scrypt_n=2 ** 4)
        peppers = helper.PepperStore(root=str(tmp_path / 'pepper'))
        service = helper.HelperService(connection=conn, core=object(),
                                       authorize=no_polkit, pin_store=pins,
                                       pepper_store=peppers)
        service.register()
        owned = []
        Gio.bus_own_name_on_connection(
            conn, helper.BUS_NAME, Gio.BusNameOwnerFlags.NONE,
            lambda *a: owned.append(True), None)
        assert _pump_until(lambda: owned)
        oo7 = FakeOo7(str(short / 'oo7.sock'))
        yield Phone(tmp_path, address, short / 'oo7.sock', pins, peppers,
                    oo7)
    finally:
        if oo7 is not None:
            oo7.close()
        if service is not None:
            service.unregister()
        if conn is not None:
            conn.close_sync(None)
        private_dbus.stop(proc)
        shutil.rmtree(short, ignore_errors=True)


def _pump_until(predicate, seconds=5.0):
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        ctx.iteration(False)
        time.sleep(0.005)
    return predicate()


class Phone:
    def __init__(self, root, address, oo7_path, pins, peppers, oo7):
        self.root = root
        self.address = address
        self.oo7_path = oo7_path
        self.pins = pins
        self.peppers = peppers
        self.oo7 = oo7
        self.uid = os.getuid()

    @property
    def wrap(self):
        return self.root / 'share' / 'xx-os' / 'keyring.wrap'

    def run(self, args, stdin=''):
        env = {
            'PATH': '/usr/bin:/bin',
            'HOME': str(self.root / 'home'),
            'XDG_DATA_HOME': str(self.root / 'share'),
            'OO7_PAM_SOCKET': str(self.oo7_path),
            'USER': 'phone',
            'XX_KEYRING_WAIT_MS': '2000',
            'XX_KEYRING_ARGON2': '64,1,1',
            'DBUS_SYSTEM_BUS_ADDRESS': self.address,
        }
        proc = subprocess.Popen([BIN, *args], env=env,
                                stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        proc.stdin.write(stdin.encode())
        proc.stdin.close()
        # The helper object answers from this thread's main context.
        if not _pump_until(lambda: proc.poll() is not None, RUN_TIMEOUT):
            proc.kill()
            proc.wait(5)
            raise AssertionError(f'xx-keyring {args} did not finish')
        out, err = proc.stdout.read(), proc.stderr.read()
        proc.stdout.close()
        proc.stderr.close()
        for pin in ('123456', '24680', '000000'):
            assert pin.encode() not in out + err, 'a PIN reached the output'
        return proc.returncode, out.decode(), err.decode()


def test_unlock_add_and_change_through_the_real_helper(phone):
    assert phone.pins.set_pin(phone.uid, '', '123456') == (True, 0)
    code, out, err = phone.run(['unlock'], '123456\n')
    assert code == 0, err
    text = phone.wrap.read_text()
    pid = phone.peppers.pepper_id(phone.uid)
    assert text.startswith(f'xx-keyring-wrap 2 {pid}\n')
    key = phone.peppers.derive(phone.uid, '123456')
    assert key.hex() not in text + out + err
    pepper = Path(phone.peppers.path(phone.uid)).read_bytes()
    assert pepper.hex() not in text + out + err
    first = phone.oo7.secrets[0]

    # The bracket: add (one KeyringKeyPair call), SetPin, unlock.
    assert phone.run(['add'], '123456\n24680\n')[0] == 0
    assert len(phone.wrap.read_text().splitlines()) == 3
    assert phone.pins.set_pin(phone.uid, '123456', '24680') == (True, 0)
    assert phone.run(['unlock'], '24680\n')[0] == 0
    assert len(phone.wrap.read_text().splitlines()) == 2
    assert phone.oo7.secrets == [first, first]


def test_wrong_pins_count_in_the_helpers_lockout(phone):
    assert phone.pins.set_pin(phone.uid, '', '123456') == (True, 0)
    assert phone.run(['unlock'], '123456\n')[0] == 0
    for _ in range(helper.PIN_FAIL_THRESHOLD - 1):
        assert phone.run(['unlock'], '000000\n')[0] == 6
    code, out, _err = phone.run(['unlock'], '000000\n')
    assert code == 7
    assert int(out.strip()) > 0
    # The lock screen's VerifyPin sees the same lockout.
    ok, retry, _has = phone.pins.verify_pin(phone.uid, '123456')
    assert not ok and retry > 0


def test_no_pin_auto_and_lost_pepper(phone):
    assert phone.run(['unlock', '--auto'])[0] == 0
    assert not phone.wrap.exists()
    assert phone.run(['unlock'], '\n')[0] == 0
    assert phone.run(['unlock', '--auto'])[0] == 0
    assert len(phone.oo7.secrets) == 2
    assert phone.oo7.secrets[0] == phone.oo7.secrets[1]
    before = phone.wrap.read_bytes()
    os.unlink(phone.peppers.path(phone.uid))
    code, _out, err = phone.run(['unlock'], '\n')
    assert code == 9, err
    assert "can't be opened" in err
    assert phone.wrap.read_bytes() == before
    assert phone.run(['reset'], '\n')[0] == 0
    assert not phone.wrap.exists()
    assert phone.run(['unlock'], '\n')[0] == 0
    assert phone.oo7.secrets[2] != phone.oo7.secrets[0]
