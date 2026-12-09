// SPDX-License-Identifier: MPL-2.0
//! xx-dock: the xx-os dock controller (design `docs/pixel-9-pro-design.md`
//! §4.2, milestone M-C2).
//!
//! One Hyprland session, two profiles (handset, desk), three modes:
//!
//! | mode       | when                                   | `xx/active` link | `xx-desk.target` |
//! |------------|----------------------------------------|------------------|------------------|
//! | `handset`  | no external monitor, no keyboard       | handset          | stopped          |
//! | `keyboard` | a hardware keyboard, no monitor (C1)   | handset          | stopped          |
//! | `desk`     | an external monitor, keyboard or not   | desk             | started          |
//!
//! The daemon reconciles, it does not toggle: at start, and one debounce
//! after any hot-plug event, it reads what is connected *now* and changes
//! only what differs. Every side effect goes through the traits in
//! [`system`], so the tests drive it with fakes.

#![forbid(unsafe_code)]
#![deny(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::panic,
    clippy::indexing_slicing
)]
#![cfg_attr(
    test,
    allow(
        clippy::unwrap_used,
        clippy::expect_used,
        clippy::panic,
        clippy::indexing_slicing
    )
)]

pub mod config;
pub mod control;
pub mod daemon;
pub mod debounce;
pub mod error;
pub mod files;
pub mod hypr;
pub mod inputs;
pub mod keyboard;
pub mod log;
pub mod mode;
pub mod process;
pub mod reconcile;
pub mod system;
pub mod systemd;
pub mod uevent;

pub use error::Error;
pub use mode::Mode;
