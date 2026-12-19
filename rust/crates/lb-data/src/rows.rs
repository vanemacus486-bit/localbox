//! Row normalization + quarter/batch assignment (port of the pure data logic in
//! `douyin_lib.py`: `quarter_of`, `split_even`, `media_fields`, `load_rows`,
//! `assign_batches`).

use indexmap::IndexMap;
use serde_json::{Map, Value};
use std::path::Path;

/// One library row. Field insertion order matters: it is serialized verbatim
/// into the page payload (Python dict insertion order).
pub type Row = IndexMap<String, Value>;

// ---------------------------------------------------------------------------
// Python value semantics (the builder output must match CPython byte for byte)
// ---------------------------------------------------------------------------

/// Python truthiness of a decoded JSON value.
pub(crate) fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// `str(v)` for a decoded JSON value (containers get a repr-ish rendering).
pub(crate) fn py_str(v: &Value) -> String {
    match v {
        Value::Null => "None".to_string(),
        Value::Bool(b) => (if *b { "True" } else { "False" }).to_string(),
        Value::Number(n) => n.to_string(),
        Value::String(s) => s.clone(),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            let parts: Vec<String> = map
                .iter()
                .map(|(k, v)| format!("'{}': {}", k, py_repr(v)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn py_repr(v: &Value) -> String {
    match v {
        Value::String(s) => format!("'{s}'"),
        other => py_str(other),
    }
}

/// `str(v or "")`.
pub(crate) fn py_str_or_empty(v: Option<&Value>) -> String {
    match v {
        Some(x) if truthy(x) => py_str(x),
        _ => String::new(),
    }
}

/// `v or <default>`.
fn val_or_default(v: Option<&Value>, default: &str) -> Value {
    match v {
        Some(x) if truthy(x) => x.clone(),
        _ => Value::String(default.to_string()),
    }
}

/// `s[:n]` — Python slices by characters, not bytes.
pub(crate) fn truncate_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Best-effort `int(v)` for decoded JSON (used for ordering keys and counters).
pub(crate) fn int_of(v: Option<&Value>) -> i64 {
    match v {
        None | Some(Value::Null) => 0,
        Some(Value::Bool(b)) => {
            if *b {
                1
            } else {
                0
            }
        }
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_u64().map(|u| u as i64))
            .unwrap_or_else(|| match n.as_f64() {
                Some(f) if f.is_finite() => f.trunc() as i64,
                _ => 0,
            }),
        Some(Value::String(s)) => s
            .trim()
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .map(|f| f.trunc() as i64)
            .unwrap_or(0),
        _ => 0,
    }
}

// ---------------------------------------------------------------------------
// quarter_of / split_even
// ---------------------------------------------------------------------------

/// `'2026-07-01 ~ 2026-07-10'` -> `'2026Q3'`; anything else -> `None`.
pub fn quarter_of(win: &str) -> Option<String> {
    let b = win.as_bytes();
    if b.len() < 7
        || !b[0..4].iter().all(|c| c.is_ascii_digit())
        || b[4] != b'-'
        || !b[5..7].iter().all(|c| c.is_ascii_digit())
    {
        return None;
    }
    let y = &win[0..4];
    let mo: i32 = win[5..7].parse().ok()?;
    // Python: "{}Q{}".format(y, (mo - 1) // 3 + 1) — floor division, so keep
    // the same floor semantics for out-of-range months (`div_euclid`).
    Some(format!("{}Q{}", y, (mo - 1).div_euclid(3) + 1))
}

/// Split `n` items evenly into at most `max_parts` groups of at most `cap`
/// (groups may exceed `cap` when the cap would need more than `max_parts`).
pub fn split_even(n: usize, cap: usize, max_parts: usize) -> Vec<usize> {
    if n <= cap {
        return vec![n];
    }
    let k = n.div_ceil(cap.max(1)).min(max_parts.max(1));
    let base = n / k;
    let extra = n % k;
    (0..k)
        .map(|i| base + if i < extra { 1 } else { 0 })
        .collect()
}

// ---------------------------------------------------------------------------
// media_fields
// ---------------------------------------------------------------------------

const NON_VIDEO: &[&str] = &["image", "album", "live", "photo", "图文", "图集", "实况"];

/// `media_fields(row)` -> `(duration_ms, media_kind, dur)`.
///
/// Keep exact milliseconds; never turn missing/invalid metadata into a short
/// video. `duration_ms` is `Value::Null` when the source value is missing,
/// boolean, non-numeric, non-finite or `<= 0`.
pub fn media_fields(row: &Row) -> (Value, String, i64) {
    media_fields_from(&|k| row.get(k))
}

/// Same, for a `serde_json` object (used by `load_rows`).
pub fn media_fields_obj(row: &Map<String, Value>) -> (Value, String, i64) {
    media_fields_from(&|k| row.get(k))
}

fn media_fields_from<'a>(get: &dyn Fn(&str) -> Option<&'a Value>) -> (Value, String, i64) {
    let kinds: Vec<String> = ["media_kind", "kind", "media_type"]
        .iter()
        .map(|k| py_str_or_empty(get(k)).to_lowercase())
        .collect();
    let is_non_video = |k: &str| NON_VIDEO.contains(&k);
    let images_non_empty = matches!(get("images"), Some(Value::Array(a)) if !a.is_empty());
    let image_info_images = matches!(
        get("image_post_info"),
        Some(Value::Object(o)) if o.get("images").map(truthy).unwrap_or(false)
    );
    let explicit_non_video = kinds.iter().any(|k| is_non_video(k))
        // Python compares str(row.get("aweme_type")) == "68".
        || match get("aweme_type") {
            Some(Value::Number(n)) => n.as_i64() == Some(68) || n.to_string() == "68",
            Some(Value::String(s)) => s == "68",
            _ => false,
        }
        || images_non_empty
        || image_info_images
        || matches!(get("is_live"), Some(Value::Bool(true)))
        || matches!(get("is_live_photo"), Some(Value::Bool(true)))
        || matches!(get("is_image"), Some(Value::Bool(true)));

    let ms_value = get("duration_ms");
    let ms: Option<&Value> = match ms_value {
        // isinstance(ms, bool) is already excluded: JSON booleans are not numbers.
        Some(Value::Number(n)) => {
            let f = n.as_f64().unwrap_or(f64::NAN);
            if f.is_finite() && f > 0.0 {
                ms_value
            } else {
                None
            }
        }
        _ => None,
    };

    let media_kind = if explicit_non_video {
        kinds
            .iter()
            .find(|k| is_non_video(k))
            .cloned()
            .unwrap_or_else(|| "image".to_string())
    } else if kinds.iter().any(|k| k == "video") {
        "video".to_string()
    } else {
        "unknown".to_string()
    };

    // Python: int(ms / 1000) when ms is valid and the post is not explicitly
    // a non-video kind; float division then truncation, so mirror it exactly.
    let dur = match ms {
        Some(v) if !explicit_non_video => {
            let f = v.as_f64().unwrap_or(0.0);
            (f / 1000.0).trunc() as i64
        }
        _ => 0,
    };

    (ms.cloned().unwrap_or(Value::Null), media_kind, dur)
}

// ---------------------------------------------------------------------------
// load_rows
// ---------------------------------------------------------------------------

/// `r.get("seq")` when Python would consider it an `int`, else the index `i`.
fn seq_value(v: Option<&Value>, i: usize) -> Value {
    match v {
        // bool is a subclass of int in Python.
        Some(Value::Bool(_)) => v.cloned().unwrap_or(Value::from(i)),
        Some(Value::Number(n)) if !n.is_f64() => Value::Number(n.clone()),
        _ => Value::from(i),
    }
}

/// Read `favorites.json` / `likes.json` into normalized rows.
/// Missing file → empty list; unreadable/malformed → empty list (like Python).
/// `kind` is `"fav"` or `"like"`.
pub fn load_rows(path: &Path, kind: &str) -> Vec<Row> {
    try_load_rows(path, kind).unwrap_or_default()
}

pub fn try_load_rows(path: &Path, kind: &str) -> Result<Vec<Row>, String> {
    let win_key = if kind == "fav" {
        "collect_window"
    } else {
        "like_window"
    };
    let items = match lb_core::jsonio::read_json(path).map_err(|e| e.to_string())? {
        None => return Ok(Vec::new()),
        Some(Value::Array(a)) if a.iter().all(Value::is_object) => a,
        _ => return Err("作品列表格式错误".into()),
    };

    let mut rows: Vec<Row> = Vec::with_capacity(items.len());
    for (i, item) in items.iter().enumerate() {
        let obj = match item {
            Value::Object(o) => o,
            _ => continue,
        };
        let aid = py_str_or_empty(obj.get("aweme_id"));
        if aid.is_empty() {
            continue;
        }
        let win = val_or_default(obj.get(win_key), "?");
        let mut row = Row::new();
        row.insert("aweme_id".to_string(), Value::String(aid.clone()));
        row.insert("seq".to_string(), seq_value(obj.get("seq"), i));
        row.insert(
            "desc".to_string(),
            Value::String(truncate_chars(&py_str_or_empty(obj.get("desc")), 160)),
        );
        row.insert("author".to_string(), val_or_default(obj.get("author"), ""));
        row.insert(
            "author_uid".to_string(),
            Value::String(py_str_or_empty(obj.get("author_uid"))),
        );
        row.insert(
            "publish".to_string(),
            Value::String(truncate_chars(&py_str_or_empty(obj.get("publish")), 16)),
        );
        row.insert(
            "digg".to_string(),
            obj.get("digg").cloned().unwrap_or(Value::Null),
        );
        let (ms, media_kind, dur) = media_fields_obj(obj);
        row.insert("duration_ms".to_string(), ms);
        row.insert("media_kind".to_string(), Value::String(media_kind));
        row.insert("dur".to_string(), Value::from(dur));
        row.insert(
            "url".to_string(),
            val_or_default(
                obj.get("url"),
                &format!("https://www.douyin.com/video/{aid}"),
            ),
        );
        row.insert("cover".to_string(), val_or_default(obj.get("cover"), ""));
        let q = match &win {
            Value::String(s) => quarter_of(s),
            _ => None,
        };
        row.insert("window".to_string(), win);
        row.insert(
            "q".to_string(),
            Value::String(q.unwrap_or_else(|| "时间未知".to_string())),
        );
        rows.push(row);
    }
    // Python sorts on r["seq"] (stable).
    rows.sort_by_key(|r| int_of(r.get("seq")));
    Ok(rows)
}

// ---------------------------------------------------------------------------
// assign_batches
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
pub struct BatchMeta {
    pub name: String,
    pub q: String,
    /// 1-based part index (1 = newest slice of the quarter).
    pub part: usize,
    pub parts: usize,
    pub count: usize,
    pub ids: Vec<String>,
}

impl BatchMeta {
    /// `{"name","q","part","parts","count","ids"}` (key order fixed).
    pub fn to_json(&self) -> Value {
        let mut m = serde_json::Map::new();
        m.insert("name".into(), Value::String(self.name.clone()));
        m.insert("q".into(), Value::String(self.q.clone()));
        m.insert("part".into(), Value::from(self.part));
        m.insert("parts".into(), Value::from(self.parts));
        m.insert("count".into(), Value::from(self.count));
        m.insert(
            "ids".into(),
            Value::Array(self.ids.iter().map(|s| Value::String(s.clone())).collect()),
        );
        Value::Object(m)
    }
}

/// `r["q"] or "时间未知"`.
fn q_label(row: &Row) -> String {
    match row.get("q") {
        Some(Value::String(s)) if !s.is_empty() => s.clone(),
        _ => "时间未知".to_string(),
    }
}

/// Sort key `((q is None), q or "ZZZZ", seq)`.
fn sort_key(row: &Row) -> (bool, String, i64) {
    let (is_none, q) = match row.get("q") {
        Some(Value::String(s)) if !s.is_empty() => (false, s.clone()),
        Some(Value::String(_)) => (false, "ZZZZ".to_string()),
        Some(Value::Null) | None => (true, "ZZZZ".to_string()),
        // A non-string q can only come from a hand-built row; Python would
        // compare it as-is. Treat it like "unknown" (None) for ordering.
        Some(other) => (true, py_str(other)),
    };
    (is_none, q, int_of(row.get("seq")))
}

fn aweme_id_of(row: &Row) -> String {
    match row.get("aweme_id") {
        Some(Value::String(s)) => s.clone(),
        Some(other) => py_str(other),
        None => String::new(),
    }
}

/// Assign `q` and `batch` on every row and return the ordered batch metadata
/// (newest quarter first, newest items first inside a quarter).
pub fn assign_batches(rows: &mut Vec<Row>, cap: usize) -> Vec<BatchMeta> {
    // 1) r["q"] = quarter_of(r.get("window")) — the "q" key already exists for
    //    rows from load_rows, so it keeps its position in the object.
    for r in rows.iter_mut() {
        let q = match r.get("window") {
            Some(Value::String(s)) => quarter_of(s),
            _ => None,
        };
        r.insert(
            "q".to_string(),
            match q {
                Some(s) => Value::String(s),
                None => Value::Null,
            },
        );
    }

    // 2) rows.sort(key=lambda r: ((r["q"] is None), r["q"] or "ZZZZ", r["seq"]))
    //    Python's sort is stable; `sort_by` on a Vec is stable too.
    let n = rows.len();
    let keys: Vec<(bool, String, i64)> = rows.iter().map(sort_key).collect();
    let mut perm: Vec<usize> = (0..n).collect();
    perm.sort_by(|&a, &b| keys[a].cmp(&keys[b]));
    let mut taken: Vec<Option<Row>> = rows.drain(..).map(Some).collect();
    let mut sorted: Vec<Row> = Vec::with_capacity(n);
    for &i in &perm {
        sorted.push(taken[i].take().unwrap_or_default());
    }
    *rows = sorted;

    // 3) Group consecutively by `q or "时间未知"`.
    let mut groups: Vec<(String, Vec<usize>)> = Vec::new();
    let mut cur: Vec<usize> = Vec::new();
    let mut label: Option<String> = None;
    for (i, r) in rows.iter().enumerate() {
        let key = q_label(r);
        if label.as_deref() != Some(key.as_str()) {
            if !cur.is_empty() {
                groups.push((label.clone().unwrap_or_default(), std::mem::take(&mut cur)));
            }
            label = Some(key);
        }
        cur.push(i);
    }
    if !cur.is_empty() {
        groups.push((label.clone().unwrap_or_default(), cur));
    }

    // 4) Newest quarter first; inside a quarter seq ascending (new -> old).
    groups.reverse();

    // 5) split_even per group; parts stay contiguous in the sorted vector.
    let mut ordered: Vec<BatchMeta> = Vec::new();
    let mut ranges: Vec<(usize, usize, String)> = Vec::new();
    for (label, idxs) in &groups {
        let sizes = split_even(idxs.len(), cap, MAX_PARTS);
        let mut at = 0usize;
        for (j, size) in sizes.iter().enumerate() {
            let part = &idxs[at..at + *size];
            at += *size;
            let name = if sizes.len() == 1 {
                label.clone()
            } else {
                format!("{} · {}/{}", label, j + 1, sizes.len())
            };
            ordered.push(BatchMeta {
                name: name.clone(),
                q: label.clone(),
                part: j + 1,
                parts: sizes.len(),
                count: part.len(),
                ids: part.iter().map(|&k| aweme_id_of(&rows[k])).collect(),
            });
            ranges.push((part.first().copied().unwrap_or(0), part.len(), name));
        }
    }

    // 6) Second loop appends `batch` to every row (existing keys stay in place).
    for (start, len, name) in ranges {
        for k in start..start + len {
            rows[k].insert("batch".to_string(), Value::String(name.clone()));
        }
    }
    ordered
}

/// `MAX_PARTS` in `douyin_lib.py` — a quarter never splits into more slices.
pub const MAX_PARTS: usize = 4;

// ---------------------------------------------------------------------------
// assign_batches over shared category rows
// ---------------------------------------------------------------------------

use crate::cats::SharedRow;

/// Sort detached copies using the same algorithm. Write the final row back
/// to the shared allocation so later category assignments remain visible.
pub fn assign_batches_shared(rows: &mut [SharedRow], cap: usize) -> Vec<BatchMeta> {
    let mut values: Vec<Row> = rows.iter().map(|r| r.borrow().clone()).collect();
    let batches = assign_batches(&mut values, cap);
    let mut by_id: std::collections::HashMap<_, _> = rows
        .iter()
        .map(|r| (aweme_id_of(&r.borrow()), r.clone()))
        .collect();
    for (slot, value) in rows.iter_mut().zip(values) {
        let shared = by_id
            .remove(&aweme_id_of(&value))
            .expect("category IDs are unique");
        *shared.borrow_mut() = value;
        *slot = shared;
    }
    batches
}
