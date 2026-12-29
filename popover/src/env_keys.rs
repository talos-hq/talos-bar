//! Typed environment variable access for `talos-popover` (see `docs/env.json`).

use std::ffi::OsString;
use std::path::PathBuf;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EnvKey {
    XdgRuntimeDir,
}

impl EnvKey {
    pub const fn name(self) -> &'static str {
        match self {
            Self::XdgRuntimeDir => "XDG_RUNTIME_DIR",
        }
    }

    pub fn var_os(self) -> Option<OsString> {
        std::env::var_os(self.name())
    }

    pub fn path(self) -> Option<PathBuf> {
        self.var_os().map(PathBuf::from)
    }
}
