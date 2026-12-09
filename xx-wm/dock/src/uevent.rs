// SPDX-License-Identifier: MPL-2.0
//! Input hot-plug events, straight from the kernel's uevent netlink socket.
//!
//! Why netlink and not a udev crate: the `udev` crates bind libudev (C,
//! `unsafe`, a link-time dependency); xx-dock needs only "something in the
//! input subsystem changed". A message is a nudge: the reconciler then
//! re-reads sysfs and the udev database, so the content of a message is
//! never trusted, and a forged one costs one extra scan.
//!
//! The socket joins both multicast groups: 1, the kernel's own events, and
//! 2, udev's re-broadcast after its rules ran (the moment `ID_INPUT_KEYBOARD`
//! is in the database). Unprivileged processes may receive both.
use std::sync::mpsc::Sender;
use std::thread;
use std::time::Duration;

use rustix::net::{netlink, AddressFamily, RecvFlags, SocketFlags, SocketType};

/// Kernel events (1) and udev events (2).
const GROUPS: u32 = 1 | 2;

/// Whether a uevent message (kernel or libudev format, NUL-separated
/// `KEY=VALUE` properties after a header) is about the input subsystem.
pub fn is_input_event(msg: &[u8]) -> bool {
    msg.split(|&b| b == 0)
        .any(|field| field == b"SUBSYSTEM=input")
}

/// Opens the socket. Fails without a kernel that has uevent netlink.
pub fn open() -> std::io::Result<rustix::fd::OwnedFd> {
    let fd = rustix::net::socket_with(
        AddressFamily::NETLINK,
        SocketType::DGRAM,
        SocketFlags::CLOEXEC,
        Some(netlink::KOBJECT_UEVENT),
    )?;
    rustix::net::bind(&fd, &netlink::SocketAddrNetlink::new(0, GROUPS))?;
    Ok(fd)
}

/// Listens on a thread. Each input event sends `msg()`; an overflowed
/// socket (events were lost) sends one too, as the state may have changed.
/// Stops when `tx` has no receiver.
pub fn spawn_listener<F>(tx: Sender<F>, msg: fn() -> F) -> std::io::Result<thread::JoinHandle<()>>
where
    F: Send + 'static,
{
    let fd = open()?;
    thread::Builder::new()
        .name("uevents".into())
        .spawn(move || {
            let mut fd = fd;
            let mut buf = vec![0u8; 64 << 10];
            let mut failures = 0u32;
            loop {
                match rustix::net::recv(&fd, &mut buf[..], RecvFlags::empty()) {
                    Ok((n, _)) => {
                        failures = 0;
                        if is_input_event(buf.get(..n).unwrap_or(&[])) && tx.send(msg()).is_err() {
                            return;
                        }
                    }
                    Err(rustix::io::Errno::INTR) => {}
                    Err(rustix::io::Errno::NOBUFS) => {
                        crate::warn!("uevent socket overflowed; rescanning");
                        if tx.send(msg()).is_err() {
                            return;
                        }
                    }
                    Err(e) => {
                        failures += 1;
                        crate::warn!("uevent socket: {e}");
                        thread::sleep(Duration::from_secs(1).saturating_mul(failures.min(30)));
                        if failures >= 3 {
                            match open() {
                                Ok(new) => {
                                    fd = new;
                                    // Events may have been missed meanwhile.
                                    if tx.send(msg()).is_err() {
                                        return;
                                    }
                                }
                                Err(e) => crate::warn!("reopening the uevent socket: {e}"),
                            }
                        }
                    }
                }
            }
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The socket opens without privileges (receiving uevents is allowed
    /// to any user). Nothing is sent or read.
    #[test]
    fn opens_unprivileged() {
        open().unwrap();
    }

    #[test]
    fn kernel_message() {
        let msg = b"add@/devices/platform/usb/1-1/input/input7\0ACTION=add\0DEVPATH=/devices/platform/usb/1-1/input/input7\0SUBSYSTEM=input\0PRODUCT=3/46d/c31c/110\0SEQNUM=1234\0";
        assert!(is_input_event(msg));
    }

    #[test]
    fn udev_message() {
        // "libudev\0", a binary header, then the properties.
        let mut msg = b"libudev\0".to_vec();
        msg.extend_from_slice(&[
            0xfe, 0xed, 0xca, 0xfe, 0x28, 0, 0, 0, 0x28, 0, 0, 0, 0x50, 0, 0, 0,
        ]);
        msg.extend_from_slice(b"ACTION=remove\0SUBSYSTEM=input\0ID_INPUT_KEYBOARD=1\0");
        assert!(is_input_event(&msg));
    }

    #[test]
    fn other_messages() {
        assert!(!is_input_event(
            b"add@/devices/x\0ACTION=add\0SUBSYSTEM=usb\0"
        ));
        assert!(!is_input_event(b"ACTION=add\0SUBSYSTEM=input_other\0"));
        assert!(!is_input_event(b"ACTION=add\0XSUBSYSTEM=input\0"));
        assert!(!is_input_event(b""));
        assert!(!is_input_event(&[0xff; 100]));
    }
}
