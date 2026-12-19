//! Recycle-bin ledger (`douyin_data/recycle.json`) — `load_recycle` and
//! `move_to_bin` in `douyin_lib.py`.

use crate::rows::{py_str, truncate_chars, truthy, Row};
use indexmap::IndexMap;
use serde_json::Value;
use std::path::Path;

/// 抖音的 filter_reason → 人话 (`REASON_LABEL` in `douyin_lib.py`).
pub const REASON_LABEL: &[(&str, &str)] = &[
    ("manual", "手动移出"),
    ("status_self_see", "仅自己可见"),
    ("status_delete", "作者已删"),
    ("deleted", "已删除"),
    ("aweme_deleted", "已删除"),
    ("private", "已设为私密"),
    ("aweme_private", "已设为私密"),
    ("status_friend_see", "仅好友可见"),
    ("status_review", "审核中"),
    ("status_prohibit", "已被下架"),
    ("status_follow_see", "仅粉丝可见"),
];

/// `REASON_LABEL.get(raw, raw or "放不出来")`.
pub fn reason_label(raw: &str) -> String {
    if let Some((_, label)) = REASON_LABEL.iter().find(|(k, _)| *k == raw) {
        return (*label).to_string();
    }
    if raw.is_empty() {
        "放不出来".to_string()
    } else {
        raw.to_string()
    }
}

/// Read `{aweme_id: {at, ts, reason, msg, src}}`; missing/corrupt → empty map.
pub fn load_recycle(data_dir: &Path) -> IndexMap<String, Value> {
    let path = data_dir.join("recycle.json");
    let mut out: IndexMap<String, Value> = IndexMap::new();
    match lb_core::jsonio::read_json(&path) {
        Ok(Some(Value::Object(map))) => {
            for (k, v) in map {
                out.insert(k, v);
            }
        }
        _ => {}
    }
    out
}

/// `int(e.get("ts") or 0)`.
fn ts_of(entry: &Value) -> i64 {
    let v = match entry {
        Value::Object(o) => o.get("ts"),
        _ => None,
    };
    match v {
        None => 0,
        Some(x) if !truthy(x) => 0,
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_u64().map(|u| u as i64))
            .unwrap_or_else(|| n.as_f64().map(|f| f.trunc() as i64).unwrap_or(0)),
        Some(Value::String(s)) => s
            .trim()
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .map(|f| f.trunc() as i64)
            .unwrap_or(0),
        Some(_) => 0,
    }
}

/// `(e.get("at") or "")[:10] or "时间未知"` / `e.get("reason") or ""`.
fn entry_string(entry: &Value, key: &str) -> String {
    let v = match entry {
        Value::Object(o) => o.get(key),
        _ => None,
    };
    match v {
        Some(x) if truthy(x) => py_str(x),
        _ => String::new(),
    }
}

/// Remove recycled ids from `fav`/`like` in place and return the bin rows
/// (deduplicated by id, sorted by recycle time, newest first).
pub fn move_to_bin(fav: &mut Vec<Row>, like: &mut Vec<Row>, data_dir: &Path) -> Vec<Row> {
    let rec = load_recycle(data_dir);
    if rec.is_empty() {
        return Vec::new();
    }

    // `picked.setdefault(aid, {"row": r, "srcs": []})["srcs"].append(src)`
    let mut picked: IndexMap<String, (Row, Vec<&'static str>)> = IndexMap::new();
    for (rows, src) in [(fav, "收藏"), (like, "喜欢")] {
        let mut keep: Vec<Row> = Vec::with_capacity(rows.len());
        for r in rows.drain(..) {
            let aid = aid_of(&r);
            if rec.contains_key(&aid) {
                match picked.get_mut(&aid) {
                    Some((_, srcs)) => srcs.push(src),
                    None => {
                        picked.insert(aid, (r, vec![src]));
                    }
                }
            } else {
                keep.push(r);
            }
        }
        // 就地清空：调用方手上的 fav/like 已经不含回收站里的条目
        *rows = keep;
    }

    let mut out: Vec<Row> = Vec::with_capacity(picked.len());
    for (aid, (mut r, srcs)) in picked {
        let empty = Value::Object(serde_json::Map::new());
        let e = rec.get(&aid).unwrap_or(&empty);
        let day_full = entry_string(e, "at");
        let day = truncate_chars(&day_full, 10);
        let day = if day.is_empty() {
            "时间未知".to_string()
        } else {
            day
        };
        let raw = entry_string(e, "reason");
        let why = reason_label(&raw);
        // window 必须以日期开头：quarter_of() 靠它算季度（年份/季度导航照旧能用）
        r.insert(
            "window".to_string(),
            Value::String(format!("{} · {}（原{}）", day, why, srcs.join("+"))),
        );
        // 卡片角标：收藏/喜欢用季度，回收站用「为什么在这」
        r.insert("tag".to_string(), Value::String(why));
        // 回收时间：新的在前（负号让它顺着 assign_batches 的升序）
        r.insert("seq".to_string(), Value::from(-ts_of(e)));
        out.push(r);
    }
    out.sort_by_key(|r| crate::rows::int_of(r.get("seq")));
    out
}

fn aid_of(row: &Row) -> String {
    match row.get("aweme_id") {
        Some(Value::String(s)) => s.clone(),
        Some(other) => py_str(other),
        None => String::new(),
    }
}
