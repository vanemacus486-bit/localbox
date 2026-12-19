//! Process-scoped account paths (port of `bridge_paths.py`).
//!
//! Environment contract kept identical to the Python tree:
//!   * `LOCALBOX_ROOT` / `BRIDGE_HOME` — library home (defaults to the project root)
//!   * `BRIDGE_ACCOUNT_ID`             — `legacy` or a 32-char lowercase hex id
//!   * `BRIDGE_PORT`                   — play resolver port (default 9021)
//!   * `BRIDGE_MANAGER_PORT`           — manager port (default 9022)

use std::path::{Path, PathBuf};

pub const DEFAULT_PORT: u16 = 9021;
pub const DEFAULT_MANAGER_PORT: u16 = 9022;

fn is_project_root(dir: &Path) -> bool {
    dir.join("assets")
        .join("frontend")
        .join("bridge.html")
        .is_file()
}

/// Find the project root. Checks, in order: `LOCALBOX_ROOT`, the executable's
/// ancestors, then the current directory's ancestors.
pub fn resolve_root() -> PathBuf {
    if let Some(v) = std::env::var_os("LOCALBOX_ROOT") {
        if !v.is_empty() {
            return PathBuf::from(v);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        let dir = exe.parent().map(Path::to_path_buf).unwrap_or_default();
        for cand in dir.ancestors() {
            if is_project_root(cand) {
                return cand.to_path_buf();
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        for cand in cwd.ancestors() {
            if is_project_root(cand) {
                return cand.to_path_buf();
            }
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

pub fn valid_account_id(id: &str) -> bool {
    id == "legacy"
        || (id.len() == 32
            && id
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()))
}

pub fn base_for(home: &Path, account: &str) -> Result<PathBuf, String> {
    if !valid_account_id(account) {
        return Err("invalid account scope".into());
    }
    if account == "legacy" {
        Ok(home.to_path_buf())
    } else {
        Ok(home.join("accounts").join(account))
    }
}

/// `douyin_data` directory for an account base (legacy base == home).
pub fn data_dir(base: &Path) -> PathBuf {
    base.join("douyin_data")
}

#[derive(Clone, Debug)]
pub struct Scope {
    pub root: PathBuf,
    pub home: PathBuf,
    pub account: String,
    pub base: PathBuf,
    pub data: PathBuf,
    pub profile: PathBuf,
    pub categories: PathBuf,
    pub port: u16,
    pub manager_port: u16,
}

impl Scope {
    pub fn new(
        root: impl Into<PathBuf>,
        home: impl Into<PathBuf>,
        account: &str,
        port: u16,
    ) -> Result<Scope, String> {
        let root = root.into();
        let home = home.into();
        let base = base_for(&home, account)?;
        let data = data_dir(&base);
        let categories = base.join("categories.json");
        let profile = base.join(".browser-profile");
        Ok(Scope {
            root,
            home,
            account: account.to_string(),
            base,
            data,
            profile,
            categories,
            port,
            manager_port: DEFAULT_MANAGER_PORT,
        })
    }

    /// Scope selected by the environment (`BRIDGE_HOME` / `BRIDGE_ACCOUNT_ID` / `BRIDGE_PORT`).
    pub fn from_env() -> Result<Scope, String> {
        let root = resolve_root();
        let home = std::env::var_os("BRIDGE_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| root.clone());
        let account = std::env::var("BRIDGE_ACCOUNT_ID").unwrap_or_else(|_| "legacy".into());
        let port = std::env::var("BRIDGE_PORT")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(DEFAULT_PORT);
        let manager_port = std::env::var("BRIDGE_MANAGER_PORT")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(DEFAULT_MANAGER_PORT);
        let mut scope = Scope::new(root, home, &account, port)?;
        scope.manager_port = manager_port;
        Ok(scope)
    }

    /// Child-process environment for a specific account (mirrors `Registry.env`).
    pub fn child_env(
        &self,
        account: &str,
        port: Option<u16>,
    ) -> Result<Vec<(String, String)>, String> {
        base_for(&self.home, account)?;
        let mut env: Vec<(String, String)> = std::env::vars().collect();
        env.retain(|(k, _)| k != "BRIDGE_ACCOUNT_ID" && k != "BRIDGE_PORT" && k != "BRIDGE_HOME");
        env.push((
            "BRIDGE_HOME".into(),
            self.home.to_string_lossy().into_owned(),
        ));
        env.push(("BRIDGE_ACCOUNT_ID".into(), account.to_string()));
        env.push(("PYTHONIOENCODING".into(), "utf-8".into()));
        env.push(("PYTHONUTF8".into(), "1".into()));
        if let Some(p) = port {
            env.push(("BRIDGE_PORT".into(), p.to_string()));
        }
        Ok(env)
    }
}
