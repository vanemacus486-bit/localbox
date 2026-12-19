//! Private local files (port of `bridge_private.py`). Importing never reads or
//! writes credentials; only the explicit `prepare_local` step does.

use std::io::Write;
use std::path::{Path, PathBuf};

pub const TEMPLATE_NAMES: &[&str] = &["fav_http_template.json", "like_http_template.json"];

/// `<data>/.private/<name>` when present, otherwise the legacy `<data>/<name>`.
pub fn template_path(data: &Path, name: &str) -> Result<PathBuf, String> {
    if !TEMPLATE_NAMES.contains(&name) {
        return Err("unknown credential template".into());
    }
    let private = data.join(".private").join(name);
    if private.exists() {
        Ok(private)
    } else {
        Ok(data.join(name))
    }
}

/// Exclusive creation of a private file (never overwrites).
pub fn write_private(path: &Path, data: &[u8]) -> Result<(), std::io::Error> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)?;
    f.write_all(data)?;
    f.flush()
}

/// Copy legacy template bytes once into `.private/`, keeping originals intact.
pub fn migrate_templates(data: &Path) -> Result<Vec<String>, String> {
    let mut copied = Vec::new();
    for name in TEMPLATE_NAMES {
        let old = data.join(name);
        let new = data.join(".private").join(name);
        if old.is_file() && !new.exists() {
            let bytes = std::fs::read(&old).map_err(|e| e.to_string())?;
            match write_private(&new, &bytes) {
                Ok(()) => copied.push((*name).to_string()),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
                Err(e) => return Err(e.to_string()),
            }
        }
    }
    Ok(copied)
}

fn random_hex32() -> String {
    use ring::rand::{SecureRandom, SystemRandom};
    let rng = SystemRandom::new();
    let mut buf = [0u8; 32];
    rng.fill(&mut buf).expect("system random");
    hex::encode(buf)
}

/// Local capability token: 64 lowercase hex chars in `<data>/.private/resolver.token`.
pub fn capability(data: &Path) -> Result<String, String> {
    let path = data.join(".private").join("resolver.token");
    if !path.exists() {
        let token = random_hex32();
        match write_private(&path, token.as_bytes()) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e.to_string()),
        }
    }
    let value = std::fs::read_to_string(&path)
        .map_err(|e| e.to_string())?
        .trim()
        .to_string();
    let valid = value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    if !valid {
        return Err("invalid local capability file; repair explicitly".into());
    }
    Ok(value)
}

/// Explicit startup/build step: migrate templates, ensure capability, publish `bridge-auth.js`.
pub fn prepare_local(data: &Path) -> Result<String, String> {
    migrate_templates(data)?;
    let value = capability(data)?;
    let script = format!(
        "/* Private local capability. Do not publish or serve this file. */\nwindow.BRIDGE_AUTH = \"{value}\";\n"
    );
    let dest = data.join("bridge-auth.js");
    let current = std::fs::read_to_string(&dest).ok();
    if current.as_deref() != Some(script.as_str()) {
        let tmp = dest.with_file_name(format!("bridge-auth.{}.tmp", random_hex32()));
        write_private(&tmp, script.as_bytes()).map_err(|e| e.to_string())?;
        if let Err(e) = std::fs::rename(&tmp, &dest) {
            let _ = std::fs::remove_file(&tmp);
            return Err(e.to_string());
        }
    }
    Ok(value)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn capability_is_stable_and_64_hex() {
        let dir = std::env::temp_dir().join(format!("lb-core-test-{}", std::process::id()));
        let data = dir.join("douyin_data");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&data).unwrap();
        let a = capability(&data).unwrap();
        assert_eq!(a.len(), 64);
        let b = capability(&data).unwrap();
        assert_eq!(a, b);
        let auth = prepare_local(&data).unwrap();
        assert_eq!(auth, a);
        let js = std::fs::read_to_string(data.join("bridge-auth.js")).unwrap();
        assert!(js.contains(&a));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
