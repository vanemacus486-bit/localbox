//! Same permanent sidecars as the Python manager. Rust's File::try_lock
//! covers byte zero (msvcrt.locking) on Windows and uses flock on Unix.
use std::{
    cell::RefCell,
    collections::HashMap,
    fs::{self, File, OpenOptions},
    path::{Path, PathBuf},
    rc::{Rc, Weak},
};

thread_local! {
    static HELD: RefCell<HashMap<PathBuf, Weak<File>>> = RefCell::new(HashMap::new());
}

/// Rc keeps the handle locked even if nested guards are dropped out of order.
#[must_use]
pub struct LedgerGuard {
    _file: Rc<File>,
}

fn acquire(dir: &Path, name: &str, blocking: bool) -> Result<LedgerGuard, String> {
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let path = dir.canonicalize().map_err(|e| e.to_string())?.join(name);
    HELD.with(|held| {
        let mut held = held.borrow_mut();
        held.retain(|_, weak| weak.strong_count() != 0);
        if let Some(file) = held.get(&path).and_then(Weak::upgrade) {
            return Ok(LedgerGuard { _file: file });
        }
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&path)
            .map_err(|e| e.to_string())?;
        if blocking {
            file.lock().map_err(|e| e.to_string())?;
        } else {
            file.try_lock().map_err(|e| match e {
                fs::TryLockError::WouldBlock => {
                    "已有登录、同步或切换任务，请等待完成或取消后重试".to_owned()
                }
                fs::TryLockError::Error(e) => e.to_string(),
            })?;
        }
        if file.metadata().map_err(|e| e.to_string())?.len() == 0 {
            file.set_len(1).map_err(|e| e.to_string())?;
        }
        let file = Rc::new(file);
        held.insert(path, Rc::downgrade(&file));
        Ok(LedgerGuard { _file: file })
    })
}

pub fn build_lock(dir: &Path) -> Result<LedgerGuard, String> {
    acquire(dir, ".bridge-build.lock", false)
}
pub fn operation_lock(home: &Path) -> Result<LedgerGuard, String> {
    acquire(home, ".bridge-operation.lock", false)
}
pub fn lock_ledger_dir(dir: &Path) -> Result<LedgerGuard, String> {
    acquire(dir, ".bridge-ledger.lock", true)
}
pub fn lock_for(ledger: &Path) -> Result<LedgerGuard, String> {
    lock_ledger_dir(ledger.parent().unwrap_or(Path::new(".")))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nested_locks_retain_the_handle_until_the_last_guard() {
        let dir = std::env::temp_dir().join(format!(
            "lb-lock-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        for (name, blocking) in [
            (".bridge-operation.lock", false),
            (".bridge-ledger.lock", true),
        ] {
            let available = || {
                std::thread::scope(|s| {
                    s.spawn(|| acquire(&dir, name, false).is_ok())
                        .join()
                        .unwrap()
                })
            };
            let a = acquire(&dir, name, blocking).unwrap();
            let b = acquire(&dir, name, blocking).unwrap();
            drop(a);
            assert!(!available());
            drop(b);
            assert!(available());
        }
        fs::remove_dir_all(dir).unwrap();
    }
}
