//! Category-rule editing API (port of the non-process parts of `bridge_categories.py`):
//! `state`, `save`, `delete`, `preview`. Spawning rebuilds stays with the caller.

use crate::cats::{self, Rule};
use crate::exclude;
use crate::recycle;
use crate::rows::{self, py_str, truncate_chars, truthy, Row};
use indexmap::IndexMap;
use regex::Regex;
use serde_json::{Map, Value};
use std::collections::HashSet;
use std::path::Path;

/// 页面表单里的四张词表 + 五个数值字段，跟 categories.json / load_categories 对齐
const WORDS: [&str; 5] = ["tags", "kw", "dance", "fit", "neg"];
const NUMS: [&str; 7] = [
    "w_tag",
    "w_kw",
    "w_dance",
    "w_fit",
    "min",
    "author_score",
    "cap",
];

const DOC: &str = "Bridge 分类规则。每个分类对象包含：id（页面 tab 子标签 key，必须唯一，小写字母/数字/下划线/短横）、label（显示名）、tags/kw/dance/fit（可选词表，子串匹配）、neg（否定词，命中一票否决）、w_tag/w_kw/w_dance/w_fit（权重）、min（总分门槛，默认 3）、author_score（作者名命中加分）、cap（每批上限）、hint（一句话说明）。所有词表都做小写子串匹配。页面里「分类」行右侧的「规则」按钮可直接改这份文件，保存后自动重建。";
const USAGE: &str = "程序启动时读取此文件；不存在的字段用内置默认值。内置分类（hot）可以在规则面板里「恢复内置规则」回到代码里的默认表；自定义分类可以在「分类」行上点标签右侧的 × 删除。";

const ID_PATTERN: &str = r"^[a-z0-9][a-z0-9_-]{0,31}$";
const ID_ERROR: &str = "分类 key 只能用小写字母 / 数字 / 下划线 / 短横，1-32 位";

fn default_of(field: &str) -> i64 {
    match field {
        "w_tag" => 3,
        "w_kw" => 0,
        "w_dance" => 2,
        "w_fit" => 1,
        "min" => 3,
        "author_score" => 1,
        "cap" => 300,
        _ => 0,
    }
}

// ---------------------------------------------------------------------------
// the page-facing entry (flattened rule + bookkeeping flags)
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
struct Entry {
    id: String,
    label: String,
    hint: String,
    builtin: bool,
    overridden: bool,
    tags: Vec<String>,
    kw: Vec<String>,
    dance: Vec<String>,
    fit: Vec<String>,
    neg: Vec<String>,
    w_tag: i64,
    w_kw: i64,
    w_dance: i64,
    w_fit: i64,
    min: i64,
    author_score: i64,
    cap: i64,
}

impl Entry {
    fn blank(cid: &str) -> Entry {
        Entry {
            id: cid.to_string(),
            label: cid.to_string(),
            hint: String::new(),
            builtin: false,
            overridden: false,
            tags: vec![],
            kw: vec![],
            dance: vec![],
            fit: vec![],
            neg: vec![],
            w_tag: 3,
            w_kw: 0,
            w_dance: 2,
            w_fit: 1,
            min: 3,
            author_score: 1,
            cap: 300,
        }
    }

    /// `_entry(cid, label, rule, builtin, overridden)`.
    fn from_rule(cid: &str, label: &str, rule: &Rule, builtin: bool, overridden: bool) -> Entry {
        let hint = if !rule.hint.is_empty() {
            rule.hint.clone()
        } else if let Some(why) = &rule.why {
            why.clone()
        } else {
            String::new()
        };
        Entry {
            id: cid.to_string(),
            // `label or cid`
            label: if label.is_empty() {
                cid.to_string()
            } else {
                label.to_string()
            },
            hint,
            builtin,
            overridden,
            tags: rule.tags.clone(),
            kw: rule.kw.clone(),
            dance: rule.dance.clone(),
            fit: rule.fit.clone(),
            neg: rule.neg.clone(),
            w_tag: rule.w_tag,
            w_kw: rule.w_kw,
            w_dance: rule.w_dance,
            w_fit: rule.w_fit,
            min: rule.min,
            author_score: rule.author_score,
            cap: rule.cap,
        }
    }

    fn words_json(&self, f: &str) -> Value {
        let list = match f {
            "tags" => &self.tags,
            "kw" => &self.kw,
            "dance" => &self.dance,
            "fit" => &self.fit,
            _ => &self.neg,
        };
        Value::Array(list.iter().map(|w| Value::String(w.clone())).collect())
    }

    fn num(&self, f: &str) -> i64 {
        match f {
            "w_tag" => self.w_tag,
            "w_kw" => self.w_kw,
            "w_dance" => self.w_dance,
            "w_fit" => self.w_fit,
            "min" => self.min,
            "author_score" => self.author_score,
            _ => self.cap,
        }
    }

    fn set_words(&mut self, f: &str, v: Vec<String>) {
        match f {
            "tags" => self.tags = v,
            "kw" => self.kw = v,
            "dance" => self.dance = v,
            "fit" => self.fit = v,
            _ => self.neg = v,
        }
    }

    fn set_num(&mut self, f: &str, v: i64) {
        match f {
            "w_tag" => self.w_tag = v,
            "w_kw" => self.w_kw = v,
            "w_dance" => self.w_dance = v,
            "w_fit" => self.w_fit = v,
            "min" => self.min = v,
            "author_score" => self.author_score = v,
            _ => self.cap = v,
        }
    }

    /// Page form object; key order is fixed:
    /// id, label, hint, builtin, overridden, tags, kw, dance, fit, neg,
    /// w_tag, w_kw, w_dance, w_fit, min, author_score, cap.
    fn to_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("id".to_string(), Value::String(self.id.clone()));
        m.insert("label".to_string(), Value::String(self.label.clone()));
        m.insert("hint".to_string(), Value::String(self.hint.clone()));
        m.insert("builtin".to_string(), Value::Bool(self.builtin));
        m.insert("overridden".to_string(), Value::Bool(self.overridden));
        for f in WORDS {
            m.insert(f.to_string(), self.words_json(f));
        }
        for f in NUMS {
            m.insert(f.to_string(), Value::from(self.num(f)));
        }
        Value::Object(m)
    }

    /// Row written into `categories.json`: id, label, hint, words..., nums...
    fn row_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("id".to_string(), Value::String(self.id.clone()));
        m.insert("label".to_string(), Value::String(self.label.clone()));
        m.insert("hint".to_string(), Value::String(self.hint.clone()));
        for f in WORDS {
            m.insert(f.to_string(), self.words_json(f));
        }
        for f in NUMS {
            m.insert(f.to_string(), Value::from(self.num(f)));
        }
        Value::Object(m)
    }

    /// The scoring rule the builder/preview would use for this draft.
    fn to_rule(&self) -> Rule {
        Rule {
            tags: self.tags.clone(),
            kw: self.kw.clone(),
            dance: self.dance.clone(),
            fit: self.fit.clone(),
            neg: self.neg.clone(),
            w_tag: self.w_tag,
            w_kw: self.w_kw,
            w_dance: self.w_dance,
            w_fit: self.w_fit,
            min: self.min,
            author_score: self.author_score,
            cap: self.cap,
            hint: self.hint.clone(),
            label: self.label.clone(),
            why: None,
        }
    }
}

// ---------------------------------------------------------------------------
// file IO
// ---------------------------------------------------------------------------

/// `_load_file()`: the categories.json object, or a fresh skeleton when the
/// file is missing/broken. `categories` is always a list.
fn load_file(categories_file: &Path) -> Map<String, Value> {
    if let Ok(Some(Value::Object(mut m))) = lb_core::jsonio::read_json(categories_file) {
        let is_list = matches!(m.get("categories"), Some(Value::Array(_)));
        if !is_list {
            m.insert("categories".to_string(), Value::Array(vec![]));
        }
        return m;
    }
    let mut m = Map::new();
    m.insert("_doc".to_string(), Value::String(DOC.to_string()));
    m.insert("_usage".to_string(), Value::String(USAGE.to_string()));
    m.insert("categories".to_string(), Value::Array(vec![]));
    m
}

/// Serialize like `json.dump(raw, f, ensure_ascii=False, indent=2)` + `"\n"`.
fn to_indent2(value: &Value) -> Result<String, String> {
    let mut buf: Vec<u8> = Vec::new();
    let formatter = serde_json::ser::PrettyFormatter::with_indent(b"  ");
    let mut ser = serde_json::Serializer::with_formatter(&mut buf, formatter);
    serde::Serialize::serialize(value, &mut ser).map_err(|e| e.to_string())?;
    let mut text = String::from_utf8(buf).map_err(|e| e.to_string())?;
    text.push('\n');
    Ok(text)
}

/// `_save_file(raw)`: setdefault `_doc` / `_usage`, then temp file + replace.
fn save_file(categories_file: &Path, raw: &mut Map<String, Value>) -> Result<(), String> {
    if !raw.contains_key("_doc") {
        raw.insert("_doc".to_string(), Value::String(DOC.to_string()));
    }
    if !raw.contains_key("_usage") {
        raw.insert("_usage".to_string(), Value::String(USAGE.to_string()));
    }
    let text = to_indent2(&Value::Object(raw.clone()))?;
    lb_core::jsonio::publish_text(categories_file, &text)
}

/// ids present in categories.json (`overridden` in `state()`).
fn overridden_ids(categories_file: &Path) -> HashSet<String> {
    let mut out = HashSet::new();
    if let Ok(Some(Value::Object(m))) = lb_core::jsonio::read_json(categories_file) {
        if let Some(Value::Array(cats)) = m.get("categories") {
            for c in cats {
                if let Value::Object(o) = c {
                    if o.get("id").map(truthy).unwrap_or(false) {
                        out.insert(py_str(o.get("id").unwrap()).trim().to_string());
                    }
                }
            }
        }
    }
    out
}

/// `state()` as structured entries.
fn entries(categories_file: &Path) -> Vec<Entry> {
    let overridden = overridden_ids(categories_file);
    let builtin_keys = cats::builtin_cat_keys();
    cats::load_categories(categories_file)
        .into_iter()
        .map(|c| {
            let builtin = builtin_keys.contains(&c.key.as_str());
            Entry::from_rule(
                &c.key,
                &c.label,
                &c.rule,
                builtin,
                overridden.contains(&c.key),
            )
        })
        .collect()
}

fn find_entry(categories_file: &Path, cid: &str) -> Option<Entry> {
    entries(categories_file).into_iter().find(|e| e.id == cid)
}

// ---------------------------------------------------------------------------
// input coercion
// ---------------------------------------------------------------------------

/// `_norm_id(v)`.
fn norm_id(v: Option<&Value>) -> Result<String, String> {
    let raw = match v {
        Some(x) if truthy(x) => py_str(x),
        _ => String::new(),
    };
    let cid = raw.trim().to_lowercase();
    let re = Regex::new(ID_PATTERN).map_err(|e| e.to_string())?;
    if !re.is_match(&cid) {
        return Err(ID_ERROR.to_string());
    }
    Ok(cid)
}

/// `_words(v)`: arrays or comma/顿号/newline separated strings.
fn words_of(v: &Value) -> Vec<String> {
    let parts: Vec<String> = match v {
        Value::Null => return Vec::new(),
        Value::String(s) => {
            let re = Regex::new("[,，、\n\r\t]+").expect("word split regex");
            re.split(s).map(|p| p.to_string()).collect()
        }
        Value::Array(items) => items
            .iter()
            .map(|p| if truthy(p) { py_str(p) } else { String::new() })
            .collect(),
        other => vec![if truthy(other) {
            py_str(other)
        } else {
            String::new()
        }],
    };
    let mut out: Vec<String> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for p in parts {
        let t = p.trim().to_string();
        if t.is_empty() || seen.contains(&t) {
            continue;
        }
        seen.insert(t.clone());
        out.push(truncate_chars(&t, 40));
    }
    out.truncate(400);
    out
}

/// `_num(field, v)`: `int(float(str(v).strip()))`, clamped per field.
fn num_of(field: &str, v: &Value) -> i64 {
    let text = py_str(v).trim().to_string();
    let parsed = text
        .parse::<f64>()
        .ok()
        .filter(|f| f.is_finite())
        .map(|f| f.trunc() as i64);
    let n = match parsed {
        Some(n) => n,
        None => default_of(field),
    };
    if field == "cap" {
        n.clamp(20, 2000)
    } else if field == "min" {
        n.clamp(1, 500)
    } else {
        n.clamp(0, 100)
    }
}

// ---------------------------------------------------------------------------
// public API
// ---------------------------------------------------------------------------

/// Merged rule list as page form objects (ordered keys: id, label, hint,
/// builtin, overridden, tags, kw, dance, fit, neg, w_tag, w_kw, w_dance,
/// w_fit, min, author_score, cap).
pub fn state(_data_dir: &Path, categories_file: &Path) -> Vec<Value> {
    entries(categories_file)
        .iter()
        .map(|e| e.to_json())
        .collect()
}

/// Add or update one rule from a payload (only present fields override), write
/// `categories.json` (indent=2 + trailing newline), return the saved entry.
pub fn save(
    data_dir: &Path,
    categories_file: &Path,
    payload: &IndexMap<String, Value>,
) -> Result<Value, String> {
    let cid = norm_id(payload.get("id"))?;
    let _guard = lb_core::ledger::lock_for(&data_dir.join("exclude.json"))?;
    save_rule(categories_file, &cid, payload)
}

/// Delete a rule (built-in keys fall back to the built-in rule). Returns the
/// dict `{ok, removed, id, builtin, cats}`.
pub fn delete(data_dir: &Path, categories_file: &Path, cid: &Value) -> Result<Value, String> {
    let cid = norm_id(Some(cid))?;
    let _guard = lb_core::ledger::lock_for(&data_dir.join("exclude.json"))?;
    let mut raw = load_file(categories_file);
    let cats = categories_of(&raw);
    let keep: Vec<Value> = cats.iter().filter(|c| row_id(c) != cid).cloned().collect();
    let removed = keep.len() != cats.len();
    if removed {
        raw.insert("categories".to_string(), Value::Array(keep));
        save_file(categories_file, &mut raw)?;
    }
    let left = state(data_dir, categories_file);
    let builtin = left.iter().any(|e| {
        e.get("id").and_then(|v| v.as_str()) == Some(cid.as_str())
            && e.get("builtin").and_then(|v| v.as_bool()) == Some(true)
    });
    let mut out = Map::new();
    out.insert("ok".to_string(), Value::Bool(true));
    out.insert("removed".to_string(), Value::Bool(removed));
    out.insert("id".to_string(), Value::String(cid));
    out.insert("builtin".to_string(), Value::Bool(builtin));
    out.insert("cats".to_string(), Value::Array(left));
    Ok(Value::Object(out))
}

/// Preview hits or suggestions for a draft rule. Returns `{count, samples}` or
/// `{suggestions}`; `Err` carries the page-facing message for invalid input.
pub fn preview(
    data_dir: &Path,
    categories_file: &Path,
    payload: &IndexMap<String, Value>,
) -> Result<Value, String> {
    let cid = norm_id(payload.get("id"))?;
    let entry = draft_rule(categories_file, &cid, payload);

    let mut fav = rows::load_rows(&data_dir.join("favorites.json"), "fav");
    let mut like = rows::load_rows(&data_dir.join("likes.json"), "like");
    recycle::move_to_bin(&mut fav, &mut like, data_dir);
    let removed = exclude::ids(data_dir, &cid);
    // The builder uses the first occurrence of each ID, with favorites first.
    let mut picked: IndexMap<String, Row> = IndexMap::new();
    for source in [&fav, &like] {
        for row in source {
            let aid = match row.get("aweme_id") {
                Some(Value::String(s)) => s.clone(),
                Some(other) => py_str(other),
                None => continue,
            };
            if removed.contains(&aid) {
                continue;
            }
            if !picked.contains_key(&aid) {
                picked.insert(aid, row.clone());
            }
        }
    }
    let values: Vec<Row> = picked.into_values().collect();

    if payload
        .get("suggestions")
        .map(|v| *v == Value::Bool(true))
        .unwrap_or(false)
    {
        let list = suggestions(&values, &entry);
        let mut out = Map::new();
        out.insert("suggestions".to_string(), Value::Array(list));
        return Ok(Value::Object(out));
    }

    let rule = entry.to_rule();
    let hits = cats::cat_hits(&values, &rule);
    let samples: Vec<Value> = hits
        .iter()
        .take(5)
        .map(|r| {
            let mut m = Map::new();
            m.insert(
                "id".to_string(),
                r.get("aweme_id").cloned().unwrap_or(Value::Null),
            );
            m.insert(
                "title".to_string(),
                r.get("desc").cloned().unwrap_or(Value::Null),
            );
            m.insert(
                "author".to_string(),
                r.get("author").cloned().unwrap_or(Value::Null),
            );
            m.insert(
                "hit".to_string(),
                r.get("hit").cloned().unwrap_or(Value::Null),
            );
            Value::Object(m)
        })
        .collect();
    let mut out = Map::new();
    out.insert("count".to_string(), Value::from(hits.len()));
    out.insert("samples".to_string(), Value::Array(samples));
    Ok(Value::Object(out))
}

// ---------------------------------------------------------------------------
// internals
// ---------------------------------------------------------------------------

fn row_id(row: &Value) -> String {
    match row {
        Value::Object(o) => match o.get("id") {
            Some(x) if truthy(x) => py_str(x).trim().to_string(),
            _ => String::new(),
        },
        _ => String::new(),
    }
}

/// `[c for c in raw.get("categories", []) if isinstance(c, dict)]`
fn categories_of(raw: &Map<String, Value>) -> Vec<Value> {
    match raw.get("categories") {
        Some(Value::Array(a)) => a.iter().filter(|c| c.is_object()).cloned().collect(),
        _ => Vec::new(),
    }
}

/// `_draft_rule(cid, payload)`: current entry + payload overrides, no write.
fn draft_rule(categories_file: &Path, cid: &str, payload: &IndexMap<String, Value>) -> Entry {
    let mut entry = find_entry(categories_file, cid).unwrap_or_else(|| Entry::blank(cid));
    if let Some(v) = payload.get("label") {
        if !v.is_null() {
            let lab = truncate_chars(py_str(v).trim(), 24);
            entry.label = if lab.is_empty() { cid.to_string() } else { lab };
        }
    }
    if let Some(v) = payload.get("hint") {
        if !v.is_null() {
            entry.hint = truncate_chars(py_str(v).trim(), 300);
        }
    }
    for f in WORDS {
        if let Some(v) = payload.get(f) {
            entry.set_words(f, words_of(v));
        }
    }
    for f in NUMS {
        if let Some(v) = payload.get(f) {
            entry.set_num(f, num_of(f, v));
        }
    }
    entry
}

/// `_save_rule(cid, payload)`.
fn save_rule(
    categories_file: &Path,
    cid: &str,
    payload: &IndexMap<String, Value>,
) -> Result<Value, String> {
    let entry = draft_rule(categories_file, cid, payload);
    let mut raw = load_file(categories_file);
    let mut cats = categories_of(&raw);
    let row = entry.row_json();
    let mut replaced = false;
    for c in cats.iter_mut() {
        if row_id(c) == cid {
            *c = row.clone();
            replaced = true;
            break;
        }
    }
    if !replaced {
        cats.push(row);
    }
    raw.insert("categories".to_string(), Value::Array(cats));
    save_file(categories_file, &mut raw)?;
    Ok(find_entry(categories_file, cid)
        .map(|e| e.to_json())
        .unwrap_or_else(|| entry.to_json()))
}

const HASHTAG: &str = r"[#＃]([^\W_][\w-]{1,39})";
const TITLE_WORD: &str = r"[^\W_]+";

/// `_suggestions(rows, rule)`: rank terms by distinct works, preferring the
/// draft name when present.
fn suggestions(rows: &[Row], entry: &Entry) -> Vec<Value> {
    let label = entry.label.to_lowercase();
    let named = label.chars().count() >= 2
        && label != entry.id
        && words_of(&Value::String(label.clone())) == vec![label.clone()];
    let used: HashSet<String> = entry
        .tags
        .iter()
        .chain(entry.kw.iter())
        .map(|t| t.to_lowercase())
        .collect();

    let hashtag = Regex::new(HASHTAG).expect("hashtag regex");
    let title_word = Regex::new(TITLE_WORD).expect("title word regex");
    let mut tags: IndexMap<String, i64> = IndexMap::new();
    let mut words: IndexMap<String, i64> = IndexMap::new();

    for row in rows {
        let desc = rows::py_str_or_empty(row.get("desc")).to_lowercase();
        // tags.update(set(_HASHTAG.findall(desc))) — once per row per tag.
        let mut seen_tags: HashSet<String> = HashSet::new();
        for cap in hashtag.captures_iter(&desc) {
            if let Some(m) = cap.get(1) {
                seen_tags.insert(m.as_str().to_string());
            }
        }
        for t in seen_tags {
            *tags.entry(t).or_insert(0) += 1;
        }
        let title = hashtag.replace_all(&desc, " ");
        let mut tokens: HashSet<String> = HashSet::new();
        for m in title_word.find_iter(&title) {
            let t = m.as_str();
            let n = t.chars().count();
            if (2..=20).contains(&n) {
                tokens.insert(t.to_string());
            }
        }
        if named && title.contains(label.as_str()) {
            tokens.insert(label.clone());
        }
        for t in tokens {
            *words.entry(t).or_insert(0) += 1;
        }
    }

    let mut candidates: Vec<(String, i64, &'static str)> = Vec::new();
    for (term, count) in &tags {
        if used.contains(term) {
            continue;
        }
        candidates.push((term.clone(), *count, "tag"));
    }
    for (term, count) in &words {
        if used.contains(term) {
            continue;
        }
        if tags.contains_key(term) {
            continue;
        }
        if *count >= 2 || *term == label {
            candidates.push((term.clone(), *count, "title"));
        }
    }
    candidates.sort_by(|a, b| {
        let ka = (
            !(named && a.0.contains(label.as_str())),
            -a.1,
            a.2,
            a.0.clone(),
        );
        let kb = (
            !(named && b.0.contains(label.as_str())),
            -b.1,
            b.2,
            b.0.clone(),
        );
        ka.cmp(&kb)
    });
    candidates
        .into_iter()
        .take(8)
        .map(|(term, count, source)| {
            let mut m = Map::new();
            m.insert("term".to_string(), Value::String(term));
            m.insert("count".to_string(), Value::from(count));
            m.insert("source".to_string(), Value::String(source.to_string()));
            Value::Object(m)
        })
        .collect()
}
