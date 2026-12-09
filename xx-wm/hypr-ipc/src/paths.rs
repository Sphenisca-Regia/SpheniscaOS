// SPDX-License-Identifier: MPL-2.0
//! Where an instance's sockets are.
use std::env;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

use crate::Error;

/// One Hyprland instance: the directory holding its two sockets.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Instance {
    dir: PathBuf,
}

impl Instance {
    /// The instance of this session.
    ///
    /// `XX_HYPR_SOCKET_DIR` names the socket directory outright (tests and
    /// debugging); otherwise it is
    /// `$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE`, as Hyprland
    /// creates it.
    pub fn from_env() -> Result<Self, Error> {
        if let Some(dir) = env::var_os("XX_HYPR_SOCKET_DIR").filter(|d| !d.is_empty()) {
            return Ok(Self::at(dir));
        }
        Self::from_vars(
            env::var_os("XDG_RUNTIME_DIR"),
            env::var_os("HYPRLAND_INSTANCE_SIGNATURE"),
        )
    }

    /// The instance for a runtime directory and an instance signature.
    pub fn from_vars(
        runtime: Option<OsString>,
        signature: Option<OsString>,
    ) -> Result<Self, Error> {
        let runtime = runtime
            .filter(|r| !r.is_empty())
            .ok_or(Error::NoInstance("XDG_RUNTIME_DIR is not set"))?;
        let signature = signature
            .filter(|s| !s.is_empty())
            .ok_or(Error::NoInstance("HYPRLAND_INSTANCE_SIGNATURE is not set"))?;
        let signature = signature.to_str().ok_or(Error::NoInstance(
            "HYPRLAND_INSTANCE_SIGNATURE is not UTF-8",
        ))?;
        if signature.contains('/') || signature == "." || signature == ".." {
            return Err(Error::NoInstance(
                "HYPRLAND_INSTANCE_SIGNATURE is not a name",
            ));
        }
        Ok(Self::at(
            PathBuf::from(runtime).join("hypr").join(signature),
        ))
    }

    /// The instance whose sockets are in `dir`.
    pub fn at(dir: impl Into<PathBuf>) -> Self {
        Self { dir: dir.into() }
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }

    /// The request socket.
    pub fn requests(&self) -> PathBuf {
        self.dir.join(".socket.sock")
    }

    /// The event socket.
    pub fn events(&self) -> PathBuf {
        self.dir.join(".socket2.sock")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn socket_paths() {
        let inst = Instance::from_vars(Some("/run/user/7".into()), Some("abc_1_2".into())).unwrap();
        assert_eq!(
            inst.requests(),
            Path::new("/run/user/7/hypr/abc_1_2/.socket.sock")
        );
        assert_eq!(
            inst.events(),
            Path::new("/run/user/7/hypr/abc_1_2/.socket2.sock")
        );
    }

    #[test]
    fn refuses_missing_or_odd_values() {
        assert!(Instance::from_vars(None, Some("a".into())).is_err());
        assert!(Instance::from_vars(Some("/run".into()), None).is_err());
        assert!(Instance::from_vars(Some("".into()), Some("a".into())).is_err());
        assert!(Instance::from_vars(Some("/run".into()), Some("".into())).is_err());
        assert!(Instance::from_vars(Some("/run".into()), Some("../x".into())).is_err());
        assert!(Instance::from_vars(Some("/run".into()), Some("..".into())).is_err());
    }
}
