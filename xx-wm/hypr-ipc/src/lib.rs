// SPDX-License-Identifier: MPL-2.0
//! XX-WM's link to Hyprland (0.57 and later; checked against v0.57.2).
//!
//! Hyprland offers two Unix sockets per instance, in
//! `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/`:
//!
//! * `.socket.sock` takes one request per connection (`j/clients`,
//!   `dispatch …`), answers it and closes;
//! * `.socket2.sock` streams events, one `NAME>>DATA` line each.
//!
//! This crate wraps both for the shell: the window list, activating and
//! closing a window, switching workspace, screen power, the session lock
//! state, and the mode xx-dock publishes. Nothing in it panics on what the
//! sockets send; malformed data is skipped or reported as an error.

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

pub mod control;
mod error;
pub mod events;
pub mod mode;
pub mod model;
pub mod paths;
pub mod request;
pub mod shell;

pub use error::Error;
pub use paths::Instance;
