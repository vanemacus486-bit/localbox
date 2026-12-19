//! Build the standalone page and hot-reload payload for exactly one account.
use crate::{
    covers, frontend, png, progress,
    refresh::{script_json, JsonStyle},
};
use chrono::{DateTime, Local};
use lb_core::{
    hash::{sha1_hex, sha1_hex_prefix},
    jsonio::{publish_text, read_json},
    paths::Scope,
    security::{aweme_id, render_page},
};
use lb_data::{
    cats, exclude, recycle,
    rows::{self, BatchMeta, Row},
};
use serde_json::{json, Map, Value};
use std::{
    collections::{HashMap, HashSet},
    fs,
    path::Path,
    time::SystemTime,
};

const MARK: &str = concat!(
    r#"<svg viewBox="0 0 64 64" width="34" height="34" aria-hidden="true">"#,
    r#"<rect x="3" y="3" width="58" height="58" rx="14" fill="rgba(255,255,255,.05)" stroke="rgba(255,255,255,.2)" stroke-width="1.5"/>"#,
    r##"<path d="M14.7 41a17.3 17.3 0 0 1 34.6 0" fill="none" stroke="#c9bb98" stroke-width="5.1" stroke-linecap="round"/>"##,
    r##"<path d="M27.5 28.2V43.5L41 35.9Z" fill="#fff"/></svg>"##
);
fn favicon() -> String {
    use std::fmt::Write;
    let mut uri = String::from("data:image/svg+xml,");
    for b in MARK.replace("width=\"34\" height=\"34\" ", "").bytes() {
        if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
            uri.push(b as char)
        } else {
            write!(uri, "%{b:02X}").unwrap()
        }
    }
    uri
}

#[derive(Clone, Copy)]
pub struct Options {
    pub no_covers: bool,
    pub force: bool,
    pub max: usize,
    pub max_like: usize,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            no_covers: false,
            force: false,
            max: 80,
            max_like: 200,
        }
    }
}

fn next_build(page: &Path) -> Result<u64, String> {
    let html = match fs::read_to_string(page) {
        Ok(s) => s,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(1),
        Err(e) => return Err(e.to_string()),
    };
    let prev = html
        .split_once("const BUILD = ")
        .and_then(|(_, s)| s.split_once(';'))
        .and_then(|(n, _)| n.parse::<u64>().ok())
        .unwrap_or(0);
    Ok(if prev >= 159999 { 1 } else { prev + 1 })
}
fn optional(path: &Path) -> Result<Option<Vec<u8>>, String> {
    match fs::read(path) {
        Ok(b) => Ok(Some(b)),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}
fn cover_names(data: &Path) -> Result<HashSet<String>, String> {
    let mut names = HashSet::new();
    let dir = data.join("covers");
    if dir.try_exists().map_err(|e| e.to_string())? {
        for item in fs::read_dir(dir).map_err(|e| e.to_string())? {
            let item = item.map_err(|e| e.to_string())?;
            if item.file_type().map_err(|e| e.to_string())?.is_file() {
                names.insert(item.file_name().to_string_lossy().into_owned());
            }
        }
    }
    Ok(names)
}
fn fingerprint(
    scope: &Scope,
    template: &str,
    labels: &str,
    count: usize,
    opt: Options,
) -> Result<String, String> {
    let mut bytes = Vec::new();
    for name in [
        "favorites.json",
        "likes.json",
        "recycle.json",
        "exclude.json",
    ] {
        if let Some(input) = optional(&scope.data.join(name))? {
            bytes.extend(input);
        }
    }
    bytes.extend(format!("{count}|{}|{}|200", opt.max, opt.max_like).as_bytes());
    bytes.extend(template.as_bytes());
    bytes.extend(format!("300|{labels}").as_bytes());
    bytes.extend(optional(&scope.categories)?.unwrap_or_else(|| b"no-categories.json".to_vec()));
    Ok(sha1_hex(&bytes))
}
fn snapshot(data: &Path) -> Result<String, String> {
    let mut newest = None;
    for name in ["favorites.json", "likes.json"] {
        let path = data.join(name);
        if path.try_exists().map_err(|e| e.to_string())? {
            let time = path
                .metadata()
                .and_then(|m| m.modified())
                .map_err(|e| e.to_string())?;
            newest = Some(time.max(newest.unwrap_or(time)));
        }
    }
    Ok(
        DateTime::<Local>::from(newest.unwrap_or_else(SystemTime::now))
            .format("%Y-%m-%d %H:%M")
            .to_string(),
    )
}
fn meta(batches: Vec<BatchMeta>) -> Value {
    Value::Array(batches.iter().map(BatchMeta::to_json).collect())
}
fn as_json(rows: Vec<Row>) -> Value {
    Value::Array(
        rows.into_iter()
            .map(|r| Value::Object(r.into_iter().collect()))
            .collect(),
    )
}
fn text_file(path: &Path, text: &str) -> Result<(), String> {
    // The legacy page writer uses text mode with native newlines.
    #[cfg(windows)]
    let text = &text.replace('\n', "\r\n");
    publish_text(path, text)
}
fn encode(value: &Value) -> Result<String, String> {
    script_json(value, JsonStyle::Python)
}

pub fn build(scope: &Scope, opt: Options) -> Result<Value, String> {
    if opt.max == 0 || opt.max_like == 0 {
        return Err("每批上限必须为正数".into());
    }
    let dir = &scope.data;
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let _build_lock = lb_core::ledger::build_lock(dir)?;
    progress::set_stage(dir, &scope.account, progress::STAGE_REBUILD, 0, None);
    let result = generate(scope, opt);
    if result.is_ok() {
        progress::clear(dir, &scope.account)
    } else {
        progress::set_stage(
            dir,
            &scope.account,
            progress::STAGE_ERROR,
            0,
            Some("本地库生成失败，请检查数据文件"),
        )
    }
    result
}

fn generate(scope: &Scope, opt: Options) -> Result<Value, String> {
    let dir = &scope.data;
    let page = dir.join("Bridge.html");
    let script = dir.join("Bridge-data.js");
    let cache = dir.join("build_fingerprint.json");
    let template = frontend::load_template(&scope.root)?;
    let shell = sha1_hex_prefix(template.as_bytes(), 12);
    let mut names = cover_names(dir)?;
    let locked = lb_core::ledger::lock_ledger_dir(dir)?;
    for file in [
        &scope.categories,
        &dir.join("exclude.json"),
        &dir.join("recycle.json"),
    ] {
        if let Some(v) = read_json(file).map_err(|e| e.to_string())? {
            if !v.is_object() {
                return Err("本地账本格式错误".into());
            }
        }
    }
    let rules = cats::load_categories(&scope.categories);
    let labels = rules
        .iter()
        .map(|c| c.label.as_str())
        .collect::<Vec<_>>()
        .join("|");
    let before = fingerprint(scope, &template, &labels, names.len(), opt)?;
    if !opt.no_covers
        && !opt.force
        && page.is_file()
        && script.is_file()
        && dir.join("stamp.png").is_file()
        && read_json(&cache)
            .ok()
            .flatten()
            .as_ref()
            .and_then(Value::as_str)
            == Some(&before)
    {
        return Ok(json!({"skipped":true}));
    }
    let mut fav = rows::try_load_rows(&dir.join("favorites.json"), "fav")?;
    let mut like = rows::try_load_rows(&dir.join("likes.json"), "like")?;
    let mut bin = recycle::move_to_bin(&mut fav, &mut like, dir);
    let mut removed = HashMap::new();
    for c in &rules {
        if c.rule.cap <= 0
            || matches!(
                c.key.as_str(),
                "fav" | "bin" | "like" | "__proto__" | "constructor" | "prototype"
            )
        {
            return Err("无效分类配置".into());
        }
        removed.insert(c.key.clone(), exclude::ids(dir, &c.key));
    }
    drop(locked);
    let mut work = HashMap::new();
    for row in fav.iter().chain(&like).chain(&bin) {
        let id = aweme_id(row["aweme_id"].as_str().unwrap_or_default())?;
        if let Some(url) = row["cover"].as_str().filter(|s| !s.is_empty()) {
            work.entry(id).or_insert_with(|| url.to_owned());
        }
    }
    let old_count = names.len();
    if !opt.no_covers && !work.is_empty() {
        covers::fetch_covers(
            dir,
            &scope.account,
            &work.into_iter().collect::<Vec<_>>(),
            6,
        );
        names = cover_names(dir)?;
    }
    for row in fav.iter_mut().chain(&mut like).chain(&mut bin) {
        if names.contains(&format!("{}.jpg", row["aweme_id"].as_str().unwrap())) {
            row.insert("cover".into(), json!(""));
        }
    }
    let mut categories = cats::build_categories(&fav, &like, &rules, &|k| {
        removed.get(k).cloned().unwrap_or_default()
    });
    let mut batches = Map::new();
    let mut data = Map::new();
    for (key, mut rows, cap) in [
        ("fav", fav, opt.max),
        ("like", like, opt.max_like),
        ("bin", bin, 200),
    ] {
        batches.insert(key.into(), meta(rows::assign_batches(&mut rows, cap)));
        data.insert(key.into(), as_json(rows));
    }
    let mut info = Map::new();
    for c in &rules {
        let selected = categories.get_mut(&c.key).ok_or("分类缺失")?;
        batches.insert(
            c.key.clone(),
            meta(rows::assign_batches_shared(selected, c.rule.cap as usize)),
        );
        info.insert(c.key.clone(), json!({"label":c.label,"hint":c.rule.hint,"count":selected.len(),"builtin":c.key=="hot"}));
    }
    // A work can occur in several categories. Serialize only after the last assignment.
    for (key, selected) in categories {
        data.insert(
            key,
            Value::Array(
                selected
                    .into_iter()
                    .map(|r| Value::Object(r.borrow().clone().into_iter().collect()))
                    .collect(),
            ),
        );
    }
    let build = next_build(&page)?;
    let snapshot = snapshot(dir)?;
    let payload = json!({"build":build,"shell":shell,"snapshot":snapshot,"data":Value::Object(data),"batches":Value::Object(batches),"cats":Value::Object(info)});
    let values = HashMap::from([
        ("DATA", encode(&payload["data"])?),
        ("BATCHES", encode(&payload["batches"])?),
        ("CATS", encode(&payload["cats"])?),
        ("BUILD", build.to_string()),
        ("SHELL", encode(&payload["shell"])?),
        ("SNAPSHOT", snapshot),
        ("MARK", MARK.into()),
        ("FAVICON", favicon()),
        ("PROTOCOL", encode(&json!("tiktokbridge:update"))?),
    ]);
    let html = render_page(&template, &values)?;
    let js = format!("window.__BRIDGE_DATA={};\n", encode(&payload)?);
    let _ledger = lb_core::ledger::lock_ledger_dir(dir)?;
    if fingerprint(scope, &template, &labels, old_count, opt)? != before {
        return Err("构建期间数据已变化，请重试".into());
    }
    let after = if old_count == names.len() {
        before
    } else {
        fingerprint(scope, &template, &labels, names.len(), opt)?
    };
    text_file(&script, &js)?;
    text_file(&page, &html)?;
    png::write_stamp(dir, build)?;
    publish_text(&cache, &json!(after).to_string())?;
    let counts: Map<_, _> = payload["data"]
        .as_object()
        .unwrap()
        .iter()
        .map(|(k, a)| (k.clone(), json!(a.as_array().unwrap().len())))
        .collect();
    Ok(json!({"skipped":false,"build":build,"rows":counts}))
}
