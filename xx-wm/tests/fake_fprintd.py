# SPDX-License-Identifier: MPL-2.0
"""A fake fprintd for tests: net.reactivated.Fprint's Manager and one Device
on a private bus, scripted by the test (no python-dbusmock needed)."""
from __future__ import annotations

from gi.repository import Gio, GLib

BUS_NAME = 'net.reactivated.Fprint'
MANAGER_PATH = '/net/reactivated/Fprint/Manager'
DEVICE_PATH = '/net/reactivated/Fprint/Device/0'
DEVICE_IFACE = 'net.reactivated.Fprint.Device'

_XML = """
<node>
  <interface name="net.reactivated.Fprint.Manager">
    <method name="GetDefaultDevice"><arg type="o" direction="out"/></method>
  </interface>
  <interface name="net.reactivated.Fprint.Device">
    <method name="Claim"><arg type="s" direction="in"/></method>
    <method name="Release"/>
    <method name="ListEnrolledFingers">
      <arg type="s" direction="in"/><arg type="as" direction="out"/>
    </method>
    <method name="DeleteEnrolledFinger"><arg type="s" direction="in"/></method>
    <method name="DeleteEnrolledFingers2"/>
    <method name="VerifyStart"><arg type="s" direction="in"/></method>
    <method name="VerifyStop"/>
    <method name="EnrollStart"><arg type="s" direction="in"/></method>
    <method name="EnrollStop"/>
    <signal name="VerifyStatus"><arg type="s"/><arg type="b"/></signal>
    <signal name="EnrollStatus"><arg type="s"/><arg type="b"/></signal>
    <property name="num-enroll-stages" type="i" access="read"/>
  </interface>
</node>
"""

_ERR = 'net.reactivated.Fprint.Error.'


class FakeFprintd:
    def __init__(self, address: str, has_device: bool = True,
                 enrolled=(), stages: int = 5) -> None:
        self.conn = Gio.DBusConnection.new_for_address_sync(
            address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        self.has_device = has_device
        self.enrolled = list(enrolled)
        self.stages = stages
        self.calls: list[str] = []
        self.claimed = False
        self.verifying = False
        self.enrolling = ''
        self.claim_error = ''
        self._ids: list[int] = []
        node = Gio.DBusNodeInfo.new_for_xml(_XML)
        for path, iface in ((MANAGER_PATH, node.interfaces[0]),
                            (DEVICE_PATH, node.interfaces[1])):
            self._ids.append(self.conn.register_object(
                path, iface, self._method, self._get_prop, None))
        self.conn.call_sync(
            'org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', 'RequestName',
            GLib.Variant('(su)', (BUS_NAME, 4)), None,
            Gio.DBusCallFlags.NONE, -1, None)

    @property
    def unique_name(self) -> str:
        return self.conn.get_unique_name()

    def _get_prop(self, _c, _s, _p, _i, name):
        if name == 'num-enroll-stages':
            return GLib.Variant('i', self.stages)
        return None

    def _method(self, _c, _sender, _path, _iface, method, params, inv):
        self.calls.append(method)
        args = params.unpack()

        def fail(name):
            inv.return_dbus_error(_ERR + name, name)

        if method == 'GetDefaultDevice':
            if not self.has_device:
                fail('NoSuchDevice')
            else:
                inv.return_value(GLib.Variant('(o)', (DEVICE_PATH,)))
            return
        if method == 'Claim':
            if self.claim_error:
                fail(self.claim_error)
                return
            if self.claimed:
                fail('AlreadyInUse')
                return
            self.claimed = True
            inv.return_value(None)
            return
        if method == 'ListEnrolledFingers':
            if not self.enrolled:
                fail('NoEnrolledPrints')
            else:
                inv.return_value(GLib.Variant('(as)', (self.enrolled,)))
            return
        if not self.claimed:
            fail('ClaimDevice')
            return
        if method == 'Release':
            self.claimed = False
            self.verifying = False
            self.enrolling = ''
        elif method == 'VerifyStart':
            if not self.enrolled:
                fail('NoEnrolledPrints')
                return
            if self.verifying:
                fail('AlreadyInUse')
                return
            self.verifying = True
        elif method == 'VerifyStop':
            self.verifying = False
        elif method == 'EnrollStart':
            self.enrolling = args[0]
        elif method == 'EnrollStop':
            self.enrolling = ''
        elif method == 'DeleteEnrolledFinger':
            if args[0] not in self.enrolled:
                fail('NoEnrolledPrints')
                return
            self.enrolled.remove(args[0])
        elif method == 'DeleteEnrolledFingers2':
            self.enrolled = []
        inv.return_value(None)

    def emit(self, signal: str, result: str, done: bool, conn=None) -> None:
        if signal == 'EnrollStatus' and result == 'enroll-completed':
            if self.enrolling and self.enrolling not in self.enrolled:
                self.enrolled.append(self.enrolling)
        (conn or self.conn).emit_signal(
            None, DEVICE_PATH, DEVICE_IFACE, signal,
            GLib.Variant('(sb)', (result, done)))
        (conn or self.conn).flush_sync(None)

    def vanish(self) -> None:
        """fprintd exits (or crashes) mid-operation."""
        for oid in self._ids:
            self.conn.unregister_object(oid)
        self._ids = []
        self.conn.close_sync(None)
