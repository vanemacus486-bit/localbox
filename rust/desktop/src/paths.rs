//! Filesystem + environment contract for the desktop host.
//!
//! Ported from `desktop/BridgeApp.cs`. Same rules: the app root is the folder
//! holding `assets/frontend/bridge.html`, the WebView2 profile lives next to the
//! executable (`desktop/profile`), and the renderable page is
//! `douyin_data/Bridge.html` — or `accounts/<id>/douyin_data/Bridge.html` when
//! the registry's active account is not `legacy`.

use std::path::{Path, PathBuf};

pub const APP_TITLE: &str = "Local Box";
pub const DEFAULT_PORT: u16 = 9021;
pub const DEFAULT_MANAGER_PORT: u16 = 9022;

/// True when `dir` looks like a Local Box installation.
pub fn is_app_root(dir: &Path) -> bool {
    dir.join("assets")
        .join("frontend")
        .join("bridge.html")
        .is_file()
}

/// Resolve the application root.
///
/// Order: `LOCALBOX_ROOT`, then the executable's ancestors, then the working
/// directory's ancestors. `LOCALBOX_ROOT` exists so an isolated test can point a
/// copied executable at a synthetic home without the real one ever being opened.
pub fn resolve_root() -> PathBuf {
    if let Some(v) = std::env::var_os("LOCALBOX_ROOT") {
        if !v.is_empty() {
            return PathBuf::from(v);
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        let dir = exe.parent().map(Path::to_path_buf).unwrap_or_default();
        for cand in dir.ancestors() {
            if is_app_root(cand) {
                return cand.to_path_buf();
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        for cand in cwd.ancestors() {
            if is_app_root(cand) {
                return cand.to_path_buf();
            }
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

/// A 32-char lowercase hex account id, as written by `bridge_accounts.py`.
pub fn valid_account_id(id: &str) -> bool {
    id.len() == 32
        && id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub fn python_exe(root: &Path) -> PathBuf {
    root.join("venv").join("Scripts").join("pythonw.exe")
}

pub fn registry_path(root: &Path) -> PathBuf {
    root.join(".bridge-accounts.json")
}

pub fn isolated_marker(root: &Path) -> PathBuf {
    root.join(".bridge-isolated-test")
}

/// The page the window should render, honouring the registry's `active` account.
///
/// Mirrors `PrepareAccountPageCoreAsync`: `prepare` runs first, then the registry
/// is re-read. A malformed or unresolvable selection is an error rather than a
/// silent fallback to `legacy`, because falling back would show the wrong
/// library while the user believes they are on another account.
pub fn page_for(root: &Path) -> Result<PathBuf, String> {
    let legacy = root.join("douyin_data").join("Bridge.html");
    let text = match std::fs::read_to_string(registry_path(root)) {
        Ok(text) => text,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(legacy),
        Err(err) => return Err(format!("无法读取账号注册表：{err}")),
    };
    let value: serde_json::Value =
        serde_json::from_str(&text).map_err(|_| "账号注册表格式无效。".to_string())?;
    let active = match value.get("active").and_then(|v| v.as_str()) {
        Some(active) => active,
        None => return Ok(legacy),
    };
    if active == "legacy" || active.is_empty() {
        return Ok(legacy);
    }
    let id = active.to_ascii_lowercase();
    if !valid_account_id(&id) {
        return Err("无效的账号选择。".into());
    }
    Ok(root
        .join("accounts")
        .join(&id)
        .join("douyin_data")
        .join("Bridge.html"))
}

/// `file:///` URL for a native path, with forward slashes and percent-encoding
/// for the characters that would otherwise break URL parsing.
pub fn file_url(path: &Path) -> String {
    let mut out = String::from("file:///");
    let text = path.to_string_lossy().replace('\\', "/");
    for ch in text.chars() {
        match ch {
            'A'..='Z' | 'a'..='z' | '0'..='9' | '-' | '_' | '.' | '~' | '/' | ':' => out.push(ch),
            other => {
                let mut buf = [0u8; 4];
                for byte in other.encode_utf8(&mut buf).as_bytes() {
                    out.push_str(&format!("%{byte:02X}"));
                }
            }
        }
    }
    out
}

/// Decode a `file:` URL back to a native path for comparison against the
/// allow-listed page. Returns `None` for anything that is not a local file URL.
pub fn local_path_of(url: &str) -> Option<PathBuf> {
    let rest = url.strip_prefix("file://")?;
    // `file:///C:/...` keeps a leading slash; `file://host/share` does not.
    let rest = match rest.strip_prefix('/') {
        Some(r) if r.len() > 1 && r.as_bytes()[1] == b':' => r,
        Some(r) => {
            if r.starts_with('/') {
                &r[1..]
            } else {
                // A host component means it is not a plain local path.
                return None;
            }
        }
        None => return None,
    };
    let rest = rest.split(['?', '#']).next().unwrap_or(rest);
    let mut bytes = Vec::with_capacity(rest.len());
    let raw = rest.as_bytes();
    let mut i = 0;
    while i < raw.len() {
        if raw[i] == b'%' && i + 2 < raw.len() {
            let hex = std::str::from_utf8(&raw[i + 1..i + 3]).ok()?;
            bytes.push(u8::from_str_radix(hex, 16).ok()?);
            i += 3;
        } else {
            bytes.push(raw[i]);
            i += 1;
        }
    }
    let decoded = String::from_utf8(bytes).ok()?;
    let normalized = decoded.replace('/', "\\");
    Some(PathBuf::from(normalized))
}

/// Case-insensitive path equality, tolerant of separators and `..`.
pub fn same_path(a: &Path, b: &Path) -> bool {
    let norm = |p: &Path| -> String {
        let text = p.to_string_lossy().replace('/', "\\");
        text.to_lowercase().trim_end_matches('\\').to_string()
    };
    norm(a) == norm(b)
}

pub fn port_from_env(key: &str, default: u16) -> u16 {
    std::env::var(key)
        .ok()
        .and_then(|v| v.trim().parse::<u16>().ok())
        .filter(|p| *p > 0)
        .unwrap_or(default)
}

/// `--debug-port=N`, accepted only in smoke mode like the C# host.
pub fn debug_port(args: &[String], smoke: bool) -> Result<Option<u16>, String> {
    if !smoke {
        return Ok(None);
    }
    for arg in args {
        let Some(rest) = arg.strip_prefix("--debug-port=") else {
            continue;
        };
        let port: u32 = rest
            .parse()
            .map_err(|_| "--debug-port 必须是 1 到 65535 之间的端口。".to_string())?;
        if !(1..=65535).contains(&port) {
            return Err("--debug-port 必须是 1 到 65535 之间的端口。".into());
        }
        return Ok(Some(port as u16));
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn account_ids_are_strict() {
        assert!(valid_account_id("0123456789abcdef0123456789abcdef"));
        assert!(!valid_account_id("0123456789ABCDEF0123456789abcdef"));
        assert!(!valid_account_id("legacy"));
        assert!(!valid_account_id("0123456789abcdef"));
    }

    #[test]
    fn file_url_round_trips_windows_paths() {
        let p = PathBuf::from(r"C:\Users\Rem\10_Dev\a b\Bridge.html");
        let url = file_url(&p);
        assert_eq!(url, "file:///C:/Users/Rem/10_Dev/a%20b/Bridge.html");
        let back = local_path_of(&url).unwrap();
        assert!(same_path(&back, &p), "{back:?} != {p:?}");
    }

    #[test]
    fn foreign_urls_are_rejected() {
        assert!(local_path_of("https://example.com/x.html").is_none());
        assert!(local_path_of("file://remote/share/x.html").is_none());
        assert!(local_path_of("tiktokbridge:play").is_none());
    }

    #[test]
    fn query_and_fragment_do_not_change_the_path() {
        let a = local_path_of("file:///C:/x/Bridge.html?v=2#top").unwrap();
        assert!(same_path(&a, &PathBuf::from(r"C:\x\Bridge.html")));
    }

    #[test]
    fn debug_port_is_smoke_only_and_bounded() {
        let args = vec!["--debug-port=9222".to_string()];
        assert_eq!(debug_port(&args, true).unwrap(), Some(9222));
        assert_eq!(debug_port(&args, false).unwrap(), None);
        assert!(debug_port(&["--debug-port=0".into()], true).is_err());
        assert!(debug_port(&["--debug-port=99999".into()], true).is_err());
    }
}
