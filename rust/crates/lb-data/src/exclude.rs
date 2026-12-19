//! Category "removed" ledger (`douyin_data/exclude.json`) — port of `bridge_exclude.py`.

use crate::rows::{py_str, truncate_chars};
use indexmap::IndexMap;
use serde_json::{Map, Value};
use std::collections::HashSet;
use std::path::{Path, PathBuf};

pub const TAB: &str = "hot";

fn ledger_path(data_dir: &Path) -> PathBuf {
    data_dir.join("exclude.json")
}

/// `_load_raw()`: `{tab: {...}}`; missing/corrupt → empty.
fn load_raw(data_dir: &Path) -> Map<String, Value> {
    match lb_core::jsonio::read_json(&ledger_path(data_dir)) {
        Ok(Some(Value::Object(map))) => map,
        _ => Map::new(),
    }
}

/// `_save_raw()`: `json.dump(..., ensure_ascii=False, indent=1)` via temp+replace.
fn save_raw(data_dir: &Path, raw: &Map<String, Value>) -> Result<(), String> {
    lb_core::jsonio::atomic_json(&ledger_path(data_dir), &Value::Object(raw.clone()))
}

/// `{aweme_id: {at, author, desc}}` for one tab; corrupt/missing → empty.
pub fn load(data_dir: &Path, tab: &str) -> IndexMap<String, Value> {
    match load_raw(data_dir).get(tab) {
        Some(Value::Object(map)) => map.iter().map(|(k, v)| (k.clone(), v.clone())).collect(),
        _ => IndexMap::new(),
    }
}

pub fn ids(data_dir: &Path, tab: &str) -> HashSet<String> {
    load(data_dir, tab).keys().cloned().collect()
}

pub fn count(data_dir: &Path, tab: &str) -> usize {
    load(data_dir, tab).len()
}

/// `[{id, at, author, desc}]`, newest first (`bridge_exclude.items`).
pub fn items(data_dir: &Path, tab: &str) -> Vec<Value> {
    let book = load(data_dir, tab);
    let rows: Vec<Value> = book
        .iter()
        .map(|(k, v)| {
            // dict(v, id=k): the entry's own keys first, `id` appended (or
            // replaced in place when the entry already carried one).
            let mut obj: Map<String, Value> = match v {
                Value::Object(o) => o.clone(),
                _ => Map::new(),
            };
            obj.insert("id".to_string(), Value::String(k.clone()));
            Value::Object(obj)
        })
        .collect();
    // Python: sort(key=at, reverse=True) — stable, so equal `at` values keep
    // the ledger's insertion order.
    let keys: Vec<String> = rows
        .iter()
        .map(|r| match r.get("at") {
            Some(Value::String(s)) => s.clone(),
            Some(other) => py_str(other),
            None => String::new(),
        })
        .collect();
    let mut order: Vec<usize> = (0..rows.len()).collect();
    order.sort_by(|&a, &b| keys[b].cmp(&keys[a]));
    order.into_iter().map(|i| rows[i].clone()).collect()
}

/// One read/modify/replace for the entire selection, including undo.
pub fn edit(
    data_dir: &Path,
    ids: &[String],
    author: &str,
    desc: &str,
    tab: &str,
    undo: bool,
) -> Result<usize, String> {
    let path = ledger_path(data_dir);
    let _guard = lb_core::ledger::lock_for(&path)?;
    let mut raw = match lb_core::jsonio::read_json(&path).map_err(|_| "无法读取移出记录")? {
        Some(Value::Object(obj)) => obj,
        None => Map::new(),
        _ => return Err("移出记录格式错误".into()),
    };
    let book = raw
        .entry(tab.to_owned())
        .or_insert_with(|| serde_json::json!({}))
        .as_object_mut()
        .ok_or("移出记录格式错误")?;
    let before = book.len();
    let entry = serde_json::json!({"at":chrono::Local::now().format("%Y-%m-%d %H:%M").to_string(),"author":truncate_chars(author,60),"desc":truncate_chars(desc,80)});
    for id in ids {
        let id = id.trim();
        if id.is_empty() {
            return Err("empty aweme_id".into());
        }
        if undo {
            book.shift_remove(id);
        } else {
            book.insert(id.to_owned(), entry.clone());
        }
    }
    let count = book.len();
    if !undo || before != count {
        save_raw(data_dir, &raw)?;
    }
    Ok(count)
}

pub fn add(dir: &Path, id: &str, author: &str, desc: &str, tab: &str) -> Result<usize, String> {
    edit(dir, &[id.to_owned()], author, desc, tab, false)
}
pub fn remove(dir: &Path, id: &str, tab: &str) -> Result<usize, String> {
    edit(dir, &[id.to_owned()], "", "", tab, true)
}
