// SPDX-License-Identifier: MPL-2.0
//! xx-keyring: opens the oo7 login keyring at the phone's first PIN unlock.
//!
//! The keyring's secret is a random 32-byte master, never the PIN. The
//! master is kept wrapped (encrypted) under each PIN that may open it (see
//! [`wrap`]); the shell's lock screen hands the PIN to `xx-keyring unlock`,
//! which unwraps the master and passes it to oo7-daemon over its PAM socket
//! (see [`pam`]). A PIN change only re-wraps the master, so the keyring
//! itself is never re-keyed and cannot end up under a PIN the user lost.

pub mod cli;
pub mod gvariant;
pub mod hex;
pub mod ops;
pub mod pam;
pub mod store;
pub mod wrap;
