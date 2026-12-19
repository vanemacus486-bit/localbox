//! Shared helpers for the `lb-data` integration tests.
#![allow(dead_code)]

use std::path::{Path, PathBuf};

pub struct Scratch(PathBuf);
impl std::ops::Deref for Scratch {type Target=Path; fn deref(&self)->&Path {&self.0}}
impl Drop for Scratch {fn drop(&mut self){let _=std::fs::remove_dir_all(&self.0);}}
/// Fresh, empty temp directory for one test.
pub fn temp_dir(name: &str) -> Scratch {
    let dir = std::env::temp_dir().join(format!("lb-data-test-{}-{}", name, std::process::id()));
    let dir=dir.with_extension(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos().to_string());
    std::fs::create_dir_all(&dir).expect("create temp dir");
    Scratch(dir)
}

pub fn write(path: &Path, text: &str) {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).expect("create parent");
    }
    std::fs::write(path, text).expect("write file");
}

/// `{"aweme_id":..,"seq":..,...}` for the `favorites.json` / `likes.json` shape.
pub fn lib_entry(pairs: &[(&str, serde_json::Value)]) -> serde_json::Value {
    let mut m = serde_json::Map::new();
    for (k, v) in pairs {
        m.insert(k.to_string(), v.clone());
    }
    serde_json::Value::Object(m)
}
