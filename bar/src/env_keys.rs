//! Typed environment variable access for `talos-bar-rs` (see `docs/env.json`).

use std::ffi::OsString;
use std::path::PathBuf;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EnvKey {
    Home,
    Path,
    TalosBarAgendaCmd,
    TalosBarDiskRoot,
    TalosBarDiskThreshold,
    TalosBarPython,
    TalosBarScreen,
    TalosBarScripts,
    TalosBarTasksCmd,
    Tz,
    XdgCacheHome,
    XdgConfigHome,
    XdgRuntimeDir,
    XdgStateHome,
}

impl EnvKey {
    pub const fn name(self) -> &'static str {
        match self {
            Self::Home => "HOME",
            Self::Path => "PATH",
            Self::TalosBarAgendaCmd => "TALOS_BAR_AGENDA_CMD",
            Self::TalosBarDiskRoot => "TALOS_BAR_DISK_ROOT",
            Self::TalosBarDiskThreshold => "TALOS_BAR_DISK_THRESHOLD",
            Self::TalosBarPython => "TALOS_BAR_PYTHON",
            Self::TalosBarScreen => "TALOS_BAR_SCREEN",
            Self::TalosBarScripts => "TALOS_BAR_SCRIPTS",
            Self::TalosBarTasksCmd => "TALOS_BAR_TASKS_CMD",
            Self::Tz => "TZ",
            Self::XdgCacheHome => "XDG_CACHE_HOME",
            Self::XdgConfigHome => "XDG_CONFIG_HOME",
            Self::XdgRuntimeDir => "XDG_RUNTIME_DIR",
            Self::XdgStateHome => "XDG_STATE_HOME",
        }
    }

    pub fn var(self) -> Option<String> {
        std::env::var(self.name()).ok()
    }

    pub fn var_os(self) -> Option<OsString> {
        std::env::var_os(self.name())
    }

    pub fn non_empty_path(self) -> Option<PathBuf> {
        self.var_os().filter(|v| !v.is_empty()).map(PathBuf::from)
    }
}

pub fn xdg_dir(key: EnvKey, home_fallback: &str) -> Option<PathBuf> {
    key.non_empty_path().or_else(|| {
        EnvKey::Home
            .var_os()
            .map(|home| PathBuf::from(home).join(home_fallback))
    })
}
