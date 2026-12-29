//! Typed environment variable access for `talos-searchd` (see `docs/env.json`).

use std::ffi::OsString;
use std::path::PathBuf;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EnvKey {
    Home,
    XdgConfigHome,
    XdgRuntimeDir,
    XdgStateHome,
}

impl EnvKey {
    pub const fn name(self) -> &'static str {
        match self {
            Self::Home => "HOME",
            Self::XdgConfigHome => "XDG_CONFIG_HOME",
            Self::XdgRuntimeDir => "XDG_RUNTIME_DIR",
            Self::XdgStateHome => "XDG_STATE_HOME",
        }
    }

    pub fn var_os(self) -> Option<OsString> {
        std::env::var_os(self.name())
    }

    pub fn path(self) -> Option<PathBuf> {
        self.var_os().map(PathBuf::from)
    }
}

pub fn xdg_dir(key: EnvKey, fallback: &str) -> Option<PathBuf> {
    key.path().filter(|p| p.is_absolute()).or_else(|| {
        EnvKey::Home
            .var_os()
            .map(|home| PathBuf::from(home).join(fallback))
    })
}
