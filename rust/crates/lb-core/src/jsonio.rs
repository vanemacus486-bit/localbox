//! JSON file helpers with the same durability rules as the Python tree:
//! retry transient Windows sharing errors on read, atomic replace on write,
//! Python-compatible `indent=1` + `ensure_ascii=False` formatting.

use serde::Serialize;
use serde_json::Value;
use std::io::Write;
use std::path::Path;
use std::time::Duration;

#[derive(Debug)]
pub enum ReadError {
    Io(std::io::Error),
    Parse(String),
}

impl std::fmt::Display for ReadError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ReadError::Io(e) => write!(f, "{e}"),
            ReadError::Parse(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for ReadError {}

fn is_sharing_denied(e: &std::io::Error) -> bool {
    matches!(e.kind(), std::io::ErrorKind::PermissionDenied)
}

/// Read a JSON file. Missing file → `Ok(None)`. Transient permission errors are
/// retried (20/40/80 ms); malformed JSON is a `Parse` error.
pub fn read_json(path: &Path) -> Result<Option<Value>, ReadError> {
    for attempt in 0..4 {
        let text = match std::fs::read_to_string(path) {
            Ok(t) => t,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(e) if is_sharing_denied(&e) && attempt < 3 => {
                std::thread::sleep(Duration::from_millis(20 * (1u64 << attempt)));
                continue;
            }
            Err(e) => return Err(ReadError::Io(e)),
        };
        return match serde_json::from_str::<Value>(&text) {
            Ok(v) => Ok(Some(v)),
            Err(e) => Err(ReadError::Parse(e.to_string())),
        };
    }
    unreachable!()
}

/// `json.dumps(value, ensure_ascii=False)` default layout: `", "` and `": "`
/// separators (serde_json's compact form has no spaces — the Python page
/// payload does, so byte parity needs this).
pub fn python_json<T: Serialize>(value: &T) -> Result<String, String> {
    struct PySpaced;
    impl serde_json::ser::Formatter for PySpaced {
        fn begin_array_value<W: std::io::Write + ?Sized>(
            &mut self,
            w: &mut W,
            first: bool,
        ) -> std::io::Result<()> {
            if !first {
                w.write_all(b", ")?;
            }
            Ok(())
        }
        fn begin_object_key<W: std::io::Write + ?Sized>(
            &mut self,
            w: &mut W,
            first: bool,
        ) -> std::io::Result<()> {
            if !first {
                w.write_all(b", ")?;
            }
            Ok(())
        }
        fn begin_object_value<W: std::io::Write + ?Sized>(
            &mut self,
            w: &mut W,
        ) -> std::io::Result<()> {
            w.write_all(b": ")
        }
    }
    let mut buf = Vec::new();
    let mut ser = serde_json::Serializer::with_formatter(&mut buf, PySpaced);
    value.serialize(&mut ser).map_err(|e| e.to_string())?;
    String::from_utf8(buf).map_err(|e| e.to_string())
}

/// Serialize with Python's `json.dump(..., ensure_ascii=False, indent=1)` layout.
pub fn to_python_json<T: Serialize>(value: &T) -> Result<String, String> {
    let mut buf = Vec::new();
    let formatter = serde_json::ser::PrettyFormatter::with_indent(b" ");
    let mut ser = serde_json::Serializer::with_formatter(&mut buf, formatter);
    value.serialize(&mut ser).map_err(|e| e.to_string())?;
    String::from_utf8(buf).map_err(|e| e.to_string())
}

fn unique_suffix() -> String {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let t = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{:x}{:x}{:x}", std::process::id(), n, t)
}

/// Atomic JSON write: temp file in the same directory, fsync, then replace.
pub fn atomic_json<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    let text = to_python_json(value)?;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let name = path
        .file_name()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default();
    let tmp = path.with_file_name(format!("{name}.{}.tmp", unique_suffix()));
    let result = (|| -> Result<(), String> {
        let mut f = std::fs::File::create(&tmp).map_err(|e| e.to_string())?;
        f.write_all(text.as_bytes()).map_err(|e| e.to_string())?;
        f.flush().map_err(|e| e.to_string())?;
        f.sync_all().map_err(|e| e.to_string())?;
        drop(f);
        replace_with_retry(&tmp, path)
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    result
}

fn replace_with_retry(from: &Path, to: &Path) -> Result<(), String> {
    let mut last = String::new();
    for attempt in 0..8 {
        match std::fs::rename(from, to) {
            Ok(()) => return Ok(()),
            Err(e) => {
                last = e.to_string();
                // Windows: a reader may hold the target open without delete sharing.
                if attempt < 7 {
                    std::thread::sleep(Duration::from_millis(25 * (attempt + 1) as u64));
                }
            }
        }
    }
    Err(last)
}

/// Replace a text file so readers see the old or the complete new content
/// (temp file in the same directory + retrying rename).
pub fn publish_text(path: &Path, text: &str) -> Result<(), String> {
    publish_bytes(path, text.as_bytes())
}

pub fn publish_bytes(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let tmp = path.with_file_name(format!("{name}.{}.tmp", unique_suffix()));
    let result = (|| -> Result<(), String> {
        let mut f = std::fs::File::create_new(&tmp).map_err(|e| e.to_string())?;
        f.write_all(bytes).map_err(|e| e.to_string())?;
        f.sync_all().map_err(|e| e.to_string())?;
        drop(f);
        replace_with_retry(&tmp, path)
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    result
}

/// Hex-encoded SHA-256 of file bytes (used for page-input fingerprints).
pub fn file_sha256(path: &Path) -> Result<String, String> {
    use sha2::{Digest, Sha256};
    let mut hasher = Sha256::new();
    let mut f = std::fs::File::open(path).map_err(|e| e.to_string())?;
    let mut buf = [0u8; 1 << 16];
    loop {
        use std::io::Read;
        let n = f.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hex::encode(hasher.finalize()))
}
