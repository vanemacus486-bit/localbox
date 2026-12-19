//! Refresh frontend scripts/styles in an existing generated page while
//! preserving embedded runtime data (port of `refresh_bridge_page.py`).
//!
//! Default is read-only (`write = false`). With `write` the page is replaced
//! atomically and read back to prove the runtime data survived.

use crate::frontend;
use regex::Regex;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::sync::OnceLock;

/// `{token in the JS source: JS constant name}` — order matters only for the
/// error message ("expected one runtime constant: X").
const CONSTANTS: [(&str, &str); 5] = [
    ("DATA", "DATA"),
    ("BATCHES", "BATCH_META"),
    ("CATS", "CAT_META"),
    ("PROTOCOL", "PROTOCOL"),
    ("BUILD", "BUILD"),
];

/// Tokens replaced in the JS source (`__DATA__`, … `__SNAPSHOT__`).
const TOKEN_NAMES: [&str; 7] = [
    "DATA", "BATCHES", "CATS", "PROTOCOL", "BUILD", "SNAPSHOT", "SHELL",
];

/// Legacy brand markup migrated in the shell (never inside library data).
const SHELL_REPLACEMENTS: [(&str, &str); 3] = [
    ("<title>Bridge</title>", "<title>Local Box</title>"),
    ("<h1>Bridge</h1>", "<h1>Local Box</h1>"),
    (
        "id=\"trebuild\" title=\"按 exclude.json 重写 Bridge.html（",
        "id=\"trebuild\" title=\"按 exclude.json 重建库页面（",
    ),
];

const AUTH_TAG: &str = "<script src=\"bridge-auth.js\"></script>";
const ACCOUNT_TAG: &str = "<script src=\"bridge-account.js\"></script>";

/// How the embedded runtime values are serialized.
///
/// `Compact` is what `lb_core::security::html_json` emits
/// (`{"fav":[{"aweme_id":"1"}]}` — serde_json's default), i.e. exactly what the
/// Rust builder writes into a page, so `refresh` is a no-op on a page the Rust
/// builder produced.
///
/// `Python` reproduces `json.dumps(value, ensure_ascii=False)` — the layout of
/// every page the Python builder wrote (`{"fav": [{"aweme_id": "1"}]}` with
/// `, ` / `: ` separators). With it `refresh` is byte-identical to
/// `refresh_bridge_page.refresh` on the real `douyin_data/Bridge.html`
/// (verified in `refresh_real_page_matches_python`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum JsonStyle {
    Compact,
    Python,
}

fn scripts_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?is)<script\b[^>]*>(.*?)</script\s*>").expect("script regex"))
}

fn styles_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?is)<style\b[^>]*>.*?</style\s*>").expect("style regex"))
}

fn runtime_script_marker() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?m)^const DATA\s*=").expect("marker regex"))
}

fn constant_regex(name: &str) -> &'static Regex {
    // Only five names ever reach here, so a tiny linear scan is plenty.
    static SLOTS: [OnceLock<Regex>; 5] = [
        OnceLock::new(),
        OnceLock::new(),
        OnceLock::new(),
        OnceLock::new(),
        OnceLock::new(),
    ];
    let slot = CONSTANTS.iter().position(|(_, n)| *n == name).unwrap_or(0);
    SLOTS[slot].get_or_init(|| {
        Regex::new(&format!(r"(?m)^const {}\s*=\s*", regex::escape(name))).expect("const regex")
    })
}

fn snapshot_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new("快照 (\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2})").expect("snapshot regex")
    })
}

fn script_terminator_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)</script\b").expect("terminator regex"))
}

fn style_terminator_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)</style\b").expect("style terminator regex"))
}

fn auth_tag_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#"<script\s+src="bridge-auth\.js"\s*>"#).expect("auth tag regex"))
}

fn bridge_styles_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r#"(?i)\bid=['\"]bridgeStyles['\"]"#).expect("bridgeStyles regex"))
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hex::encode(hasher.finalize())
}

// ---------------------------------------------------------------------------
// Python-compatible JSON rendering (used for the runtime digest, and for the
// page itself when JsonStyle::Python is selected).
// ---------------------------------------------------------------------------

/// Python `json.dumps(ensure_ascii=False)` string escaping.
fn py_string(text: &str, out: &mut String) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Python `repr(float)` — shortest round-trip digits, fixed notation while the
/// decimal point sits within `[-4, 16]`, `e±XX` outside it.
fn py_float(value: f64) -> String {
    if value.is_nan() {
        return "NaN".to_string();
    }
    if value.is_infinite() {
        return if value.is_sign_negative() {
            "-Infinity".to_string()
        } else {
            "Infinity".to_string()
        };
    }
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0".to_string()
        } else {
            "0.0".to_string()
        };
    }
    let scientific = format!("{:e}", value);
    let (mantissa, exponent) = match scientific.split_once('e') {
        Some((m, e)) => (m.to_string(), e.parse::<i32>().unwrap_or(0)),
        None => (scientific.clone(), 0),
    };
    let negative = mantissa.starts_with('-');
    let digits: String = mantissa.chars().filter(|c| c.is_ascii_digit()).collect();
    if digits.is_empty() {
        return "0.0".to_string();
    }
    let decpt = exponent + 1; // digits before the decimal point in fixed form
    let sign = if negative { "-" } else { "" };
    if decpt <= -4 || decpt > 16 {
        let mut out = String::from(sign);
        out.push_str(&digits[..1]);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        out.push('e');
        let exp = decpt - 1;
        out.push(if exp < 0 { '-' } else { '+' });
        out.push_str(&format!("{:02}", exp.abs()));
        out
    } else if decpt <= 0 {
        format!("{sign}0.{}{}", "0".repeat((-decpt) as usize), digits)
    } else if decpt as usize >= digits.len() {
        format!(
            "{sign}{}{}.0",
            digits,
            "0".repeat(decpt as usize - digits.len())
        )
    } else {
        let (whole, fraction) = digits.split_at(decpt as usize);
        format!("{sign}{whole}.{fraction}")
    }
}

fn py_number(number: &serde_json::Number, out: &mut String) {
    if let Some(i) = number.as_i64() {
        out.push_str(&i.to_string());
    } else if let Some(u) = number.as_u64() {
        out.push_str(&u.to_string());
    } else {
        out.push_str(&py_float(number.as_f64().unwrap_or(f64::NAN)));
    }
}

/// Render `value` exactly like `json.dumps(value, ensure_ascii=False,
/// sort_keys=<sorted>)`.
fn py_dumps(value: &Value, sorted: bool, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(true) => out.push_str("true"),
        Value::Bool(false) => out.push_str("false"),
        Value::Number(n) => py_number(n, out),
        Value::String(s) => py_string(s, out),
        Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                py_dumps(item, sorted, out);
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            if sorted {
                keys.sort_unstable();
            }
            out.push('{');
            for (index, key) in keys.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                py_string(key, out);
                out.push_str(": ");
                py_dumps(&map[*key], sorted, out);
            }
            out.push('}');
        }
    }
}

/// `json.dumps(values, ensure_ascii=False, sort_keys=True, allow_nan=False)`
/// — the exact bytes `refresh_bridge_page.digest()` hashes.
fn canonical_runtime_json(values: &Value) -> String {
    let mut out = String::new();
    py_dumps(values, true, &mut out);
    out
}

fn digest(values: &Value) -> String {
    sha256_hex(canonical_runtime_json(values).as_bytes())
}

/// JSON that is safe inside an HTML `<script>` element, in either the compact
/// form (`lb_core::security::html_json`) or the Python `json.dumps` form.
pub(crate) fn script_json(value: &Value, style: JsonStyle) -> Result<String, String> {
    match style {
        JsonStyle::Compact => {
            let text = serde_json::to_string(value).map_err(|e| e.to_string())?;
            Ok(text
                .replace('&', "\\u0026")
                .replace('<', "\\u003c")
                .replace('>', "\\u003e")
                .replace('\u{2028}', "\\u2028")
                .replace('\u{2029}', "\\u2029"))
        }
        JsonStyle::Python => {
            let mut text = String::new();
            py_dumps(value, false, &mut text);
            Ok(text
                .replace('&', "\\u0026")
                .replace('<', "\\u003c")
                .replace('>', "\\u003e")
                .replace('\u{2028}', "\\u2028")
                .replace('\u{2029}', "\\u2029"))
        }
    }
}

// ---------------------------------------------------------------------------
// Runtime constants
// ---------------------------------------------------------------------------

fn trim_start_whitespace(text: &str) -> &str {
    text.trim_start_matches(|c: char| c.is_whitespace())
}

fn is_json_delimiter(byte: u8) -> bool {
    matches!(
        byte,
        b' ' | b'\t' | b'\n' | b'\r' | b',' | b';' | b')' | b']' | b'}' | b'{' | b'[' | b'"'
    )
}

fn scan_json_string(bytes: &[u8], start: usize) -> Option<usize> {
    let mut index = start + 1; // skip the opening quote
    while index < bytes.len() {
        match bytes[index] {
            b'\\' => index += 2,
            b'"' => return Some(index + 1),
            _ => index += 1,
        }
    }
    None
}

/// Byte offset just past the JSON value that starts at `text[0]`.
///
/// serde_json's stream deserializer refuses `42;` (a number must be followed by
/// whitespace or a self-delineating token), while Python's `JSONDecoder`
/// `raw_decode` happily stops at the `;`. Finding the end of the value by hand
/// keeps the Python behaviour; `serde_json::from_str` still does the parsing.
fn json_value_end(text: &str) -> Option<usize> {
    let bytes = text.as_bytes();
    let first = *bytes.first()?;
    match first {
        b'{' | b'[' => {
            let mut depth = 0usize;
            let mut index = 0usize;
            while index < bytes.len() {
                match bytes[index] {
                    b'"' => {
                        index = scan_json_string(bytes, index)?;
                        continue;
                    }
                    b'{' | b'[' => depth += 1,
                    b'}' | b']' => {
                        depth = depth.checked_sub(1)?;
                        if depth == 0 {
                            return Some(index + 1);
                        }
                    }
                    _ => {}
                }
                index += 1;
            }
            None
        }
        b'"' => scan_json_string(bytes, 0),
        _ => {
            // number / true / false / null: runs to the first delimiter
            let mut index = 0usize;
            while index < bytes.len() && !is_json_delimiter(bytes[index]) {
                index += 1;
            }
            if index == 0 {
                None
            } else {
                Some(index)
            }
        }
    }
}

/// Decode the five runtime constants from the generated script.
fn runtime_values(script: &str) -> Result<Map<String, Value>, String> {
    let mut values = Map::new();
    for (token, name) in CONSTANTS {
        let regex = constant_regex(name);
        let matches: Vec<_> = regex.find_iter(script).collect();
        if matches.len() != 1 {
            return Err(format!("expected one runtime constant: {name}"));
        }
        let start = matches[0].end();
        let tail = &script[start..];
        let end = json_value_end(tail)
            .ok_or_else(|| format!("invalid runtime constant value: {name}"))?;
        let value: Value = serde_json::from_str(&tail[..end])
            .map_err(|e| format!("invalid runtime constant value: {name}: {e}"))?;
        // The value must end at a statement boundary (`\s*;` in Python).
        if !trim_start_whitespace(&tail[end..]).starts_with(';') {
            return Err(format!("invalid runtime constant boundary: {name}"));
        }
        values.insert(token.to_string(), value);
    }
    Ok(values)
}

/// One generated runtime script block: `(match start, match end, body start,
/// body end)` offsets into the page.
fn runtime_script_blocks(html: &str) -> Vec<(usize, usize, usize, usize)> {
    let marker = runtime_script_marker();
    scripts_regex()
        .captures_iter(html)
        .filter_map(|caps| {
            let whole = caps.get(0)?;
            let body = caps.get(1)?;
            if marker.is_match(&html[body.start()..body.end()]) {
                Some((whole.start(), whole.end(), body.start(), body.end()))
            } else {
                None
            }
        })
        .collect()
}

/// Replace `__NAME__` tokens in one pass; inserted text is never re-scanned.
fn substitute_runtime_tokens(source: &str, replacements: &[(String, String)]) -> String {
    let mut out = String::with_capacity(source.len());
    let mut rest = source;
    while let Some(pos) = rest.find("__") {
        out.push_str(&rest[..pos]);
        let tail = &rest[pos + 2..];
        let mut matched = None;
        for name in TOKEN_NAMES {
            if let Some(after) = tail.strip_prefix(name) {
                if let Some(after) = after.strip_prefix("__") {
                    matched = Some((name, after));
                    break;
                }
            }
        }
        match matched {
            Some((name, after)) => {
                match replacements.iter().find(|(key, _)| key == name) {
                    Some((_, value)) => out.push_str(value),
                    None => {
                        out.push_str("__");
                        out.push_str(name);
                        out.push_str("__");
                    }
                }
                rest = after;
            }
            None => {
                out.push_str("__");
                rest = tail;
            }
        }
    }
    out.push_str(rest);
    out
}

// ---------------------------------------------------------------------------
// refresh
// ---------------------------------------------------------------------------

/// Read the page, replace the generated runtime script + stylesheet from the
/// current `assets/frontend`, optionally write atomically, and return the
/// summary object (`written`, `would_change`, `page_sha256`,
/// `runtime_sha256_before`, `runtime_sha256_after`, `rows`, `build`, `snapshot`).
///
/// Uses the Python-compatible layout to avoid rewriting existing pages.
pub fn refresh(root: &Path, page_path: &Path, write: bool) -> Result<Value, String> {
    // Python layout (`", "` / `": "`): byte-identical with the pages the builder
    // writes (and with `refresh_bridge_page.py`).
    refresh_with(root, page_path, write, JsonStyle::Python)
}

/// [`refresh`] with an explicit runtime-JSON layout; pass [`JsonStyle::Python`]
/// to stay byte-identical with `refresh_bridge_page.refresh`.
pub fn refresh_with_style(
    root: &Path,
    page_path: &Path,
    write: bool,
    style: JsonStyle,
) -> Result<Value, String> {
    refresh_with(root, page_path, write, style)
}

fn refresh_with(
    root: &Path,
    page_path: &Path,
    write: bool,
    style: JsonStyle,
) -> Result<Value, String> {
    let original = std::fs::read(page_path).map_err(|e| format!("{}: {e}", page_path.display()))?;
    let html = String::from_utf8(original.clone())
        .map_err(|e| format!("{}: page is not valid UTF-8: {e}", page_path.display()))?;

    let blocks = runtime_script_blocks(&html);
    if blocks.len() != 1 {
        return Err("expected one generated runtime script".into());
    }
    let (match_start, _match_end, body_start, body_end) = blocks[0];

    let values = runtime_values(&html[body_start..body_end])?;
    let runtime_before = Value::Object(values.clone());

    let snapshots: Vec<&str> = snapshot_regex()
        .captures_iter(&html)
        .filter_map(|caps| caps.get(1).map(|m| m.as_str()))
        .collect();
    let first_snapshot = match snapshots.first() {
        Some(first) => *first,
        None => return Err("expected a single consistent existing snapshot timestamp".into()),
    };
    if snapshots.iter().any(|s| *s != first_snapshot) {
        return Err("expected a single consistent existing snapshot timestamp".into());
    }
    let snapshot = first_snapshot.to_string();

    let assets = frontend::load_assets(root)?;

    // Substitute the runtime tokens into the current JS bundle.
    let mut replacements: Vec<(String, String)> = Vec::with_capacity(6);
    for (token, _) in CONSTANTS {
        let value = values
            .get(token)
            .ok_or_else(|| format!("missing runtime value: {token}"))?;
        replacements.push((token.to_string(), script_json(value, style)?));
    }
    replacements.push(("SNAPSHOT".to_string(), snapshot.clone()));
    if assets.js.contains("__SHELL__") {
        let hash = lb_core::hash::sha1_hex_prefix(frontend::load_template(root)?.as_bytes(), 12);
        replacements.push(("SHELL".into(), script_json(&Value::String(hash), style)?));
    }
    let script = substitute_runtime_tokens(&assets.js, &replacements);

    if script_terminator_regex().is_match(&script) {
        return Err("unsafe inline script terminator".into());
    }
    let runtime_after_values = runtime_values(&script)?;
    let runtime_after = Value::Object(runtime_after_values);
    if runtime_after != runtime_before {
        return Err("runtime data changed during refresh".into());
    }

    // Migrate only known shell markup; never replace brand text in library data.
    let mut shell = html[..match_start].to_string();
    for (old, new) in SHELL_REPLACEMENTS {
        shell = shell.replace(old, new);
    }
    let mut updated = String::with_capacity(html.len() + assets.js.len() + assets.css.len());
    updated.push_str(&shell);
    updated.push_str(&html[match_start..body_start]);
    updated.push('\n');
    updated.push_str(&script);
    updated.push('\n');
    updated.push_str(&html[body_end..]);

    if auth_tag_regex().find_iter(&updated).count() != 1 {
        return Err("expected existing adjacent private capability script".into());
    }
    if !updated.contains("src=\"bridge-account.js\"") {
        updated = updated.replace(AUTH_TAG, &format!("{AUTH_TAG}\n{ACCOUNT_TAG}"));
    }

    // (Duplicate CSS validation) The paired stylesheet is upgraded in the same
    // guarded atomic write, without touching library records.
    let css = &assets.css;
    if style_terminator_regex().is_match(css) {
        return Err("unsafe inline style terminator".into());
    }
    let styles: Vec<(usize, usize)> = styles_regex()
        .find_iter(&updated)
        .map(|m| (m.start(), m.end()))
        .collect();
    let identified: Vec<(usize, usize)> = styles
        .iter()
        .copied()
        .filter(|(start, end)| bridge_styles_regex().is_match(&updated[*start..*end]))
        .collect();
    let stylesheet = format!("<style id=\"bridgeStyles\">{css}</style>");
    if identified.len() == 1 {
        let (start, end) = identified[0];
        updated = format!("{}{}{}", &updated[..start], stylesheet, &updated[end..]);
    } else if identified.is_empty() && !styles.is_empty() {
        // Legacy anonymous styles may contain local customizations: keep them
        // verbatim and install the current named sheet right after them.
        let end = styles[styles.len() - 1].1;
        updated = format!("{}{}{}", &updated[..end], stylesheet, &updated[end..]);
    } else {
        return Err("expected an existing frontend stylesheet".into());
    }

    let encoded = updated.as_bytes();
    let changed = encoded != original.as_slice();
    if write && changed {
        write_page(page_path, encoded, &original)?;
        // Prove the page we just wrote still carries the same runtime data.
        let reread =
            std::fs::read(page_path).map_err(|e| format!("{}: {e}", page_path.display()))?;
        let reread = String::from_utf8(reread)
            .map_err(|e| format!("{}: page is not valid UTF-8: {e}", page_path.display()))?;
        let found = runtime_script_blocks(&reread);
        if found.len() != 1 {
            return Err("page read-back verification failed".into());
        }
        let (_, _, start, end) = found[0];
        let reread_values = runtime_values(&reread[start..end])
            .map_err(|_| "page read-back verification failed".to_string())?;
        if Value::Object(reread_values) != runtime_before {
            return Err("page read-back verification failed".into());
        }
    }

    let rows = match values.get("DATA") {
        Some(Value::Object(data)) => {
            let mut rows = Map::new();
            for (key, value) in data.iter() {
                let count = match value {
                    Value::Array(items) => items.len(),
                    other => {
                        return Err(format!(
                            "runtime DATA.{key} is not an array ({})",
                            type_name(other)
                        ))
                    }
                };
                rows.insert(key.clone(), Value::from(count));
            }
            Value::Object(rows)
        }
        _ => return Err("runtime DATA is not an object".into()),
    };

    let mut out = Map::new();
    out.insert("written".to_string(), Value::Bool(write && changed));
    out.insert("would_change".to_string(), Value::Bool(changed));
    out.insert(
        "page_sha256".to_string(),
        Value::String(sha256_hex(encoded)),
    );
    out.insert(
        "runtime_sha256_before".to_string(),
        Value::String(digest(&runtime_before)),
    );
    out.insert(
        "runtime_sha256_after".to_string(),
        Value::String(digest(&runtime_after)),
    );
    out.insert("rows".to_string(), rows);
    out.insert(
        "build".to_string(),
        values.get("BUILD").cloned().unwrap_or(Value::Null),
    );
    out.insert("snapshot".to_string(), Value::String(snapshot));
    Ok(Value::Object(out))
}

fn type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "bool",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

/// Temp file in the page directory, fsync, concurrency re-check, then rename
/// over the page (retrying while Windows still refuses the replace).
fn write_page(page_path: &Path, encoded: &[u8], original: &[u8]) -> Result<(), String> {
    use std::io::Write;
    let parent = page_path
        .parent()
        .ok_or_else(|| "page path has no parent directory".to_string())?;
    let unique = format!(
        "{:x}{:x}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    );
    let temp = parent.join(format!(".bridge-refresh-{unique}.tmp"));
    let result = (|| -> Result<(), String> {
        {
            let mut file =
                std::fs::File::create(&temp).map_err(|e| format!("{}: {e}", temp.display()))?;
            file.write_all(encoded)
                .map_err(|e| format!("{}: {e}", temp.display()))?;
            file.flush().map_err(|e| format!("{e}"))?;
            file.sync_all().map_err(|e| format!("{e}"))?;
        }
        // The page must not have moved under us while we were rendering.
        let current =
            std::fs::read(page_path).map_err(|e| format!("{}: {e}", page_path.display()))?;
        if current != original {
            return Err("page changed concurrently; update cancelled".into());
        }
        let mut last = String::new();
        for attempt in 0..8 {
            match std::fs::rename(&temp, page_path) {
                Ok(()) => return Ok(()),
                Err(e) => {
                    last = e.to_string();
                    if attempt < 7 {
                        std::thread::sleep(std::time::Duration::from_millis(
                            25 * (attempt + 1) as u64,
                        ));
                    }
                }
            }
        }
        Err(format!("{}: {last}", page_path.display()))
    })();
    if temp.exists() {
        let _ = std::fs::remove_file(&temp);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("lb-refresh-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("assets").join("frontend")).unwrap();
        dir
    }

    fn write_asset(root: &Path, name: &str, body: &str) {
        std::fs::write(root.join("assets").join("frontend").join(name), body).unwrap();
    }

    /// The bundled JS the way `bridge.js` really looks (unescaped tokens).
    const JS: &str = "const DATA = __DATA__;\n\
const BATCH_META = __BATCHES__;\n\
const CAT_META = __CATS__;\n\
const PROTOCOL = __PROTOCOL__;\n\
const BUILD = __BUILD__;\n\
const SNAP = '快照 __SNAPSHOT__';\n";

    const CSS: &str = "/* new css */\nbody{color:#fff}";

    fn install_assets(root: &Path) {
        write_asset(root, "bridge.css", CSS);
        write_asset(root, "comments.css", "/* comments */");
        write_asset(root, "accounts.js", "// accounts\n");
        write_asset(root, "bridge.js", JS);
        write_asset(
            root,
            "bridge.html",
            "<html>__BRIDGE_CSS____BRIDGE_JS__</html>",
        );
    }

    fn page_html(script: &str, style_tag: &str) -> String {
        format!(
            "<!doctype html>\n<html><head>\n<title>Bridge</title>\n{style_tag}\n\
<script src=\"bridge-auth.js\"></script>\n</head>\n<body>\n\
<h1>Bridge</h1><span id=\"sub\">快照 2025-01-02 03:04</span>\n\
<button id=\"trebuild\" title=\"按 exclude.json 重写 Bridge.html（约 20 秒）\">重建</button>\n\
<script>{script}</script>\n</body></html>\n"
        )
    }

    const PAGE_SCRIPT: &str = "const DATA = {\"fav\": [{\"aweme_id\": \"1\"}, {\"aweme_id\": \"2\"}], \"like\": [{\"aweme_id\": \"3\"}], \"bin\": [], \"hot\": [{}]};\n\
const BATCH_META = {\"fav\": [{\"name\": \"2025Q1\"}]};\n\
const CAT_META = {\"hot\": {\"label\": \"Hot\"}};\n\
const PROTOCOL = \"tiktokbridge:update\";\n\
const BUILD = 42;\n\
const IDX = {}, BATCHES = {};\n\
note('快照 2025-01-02 03:04');\n";

    fn fixture(name: &str, style_tag: &str) -> (PathBuf, PathBuf) {
        let root = scratch(name);
        install_assets(&root);
        let page = root.join("Bridge.html");
        std::fs::write(&page, page_html(PAGE_SCRIPT, style_tag)).unwrap();
        (root, page)
    }

    #[test]
    fn refresh_replaces_script_and_style_but_keeps_runtime_data() {
        let (root, page) = fixture("basic", "<style id=\"bridgeStyles\">/* old */</style>");
        let result = refresh(&root, &page, false).unwrap();

        assert_eq!(result["would_change"], Value::Bool(true));
        assert_eq!(result["written"], Value::Bool(false));
        assert_eq!(result["build"], Value::from(42));
        assert_eq!(result["snapshot"], Value::from("2025-01-02 03:04"));
        assert_eq!(
            result["rows"],
            serde_json::json!({"fav": 2, "like": 1, "bin": 0, "hot": 1})
        );
        assert_eq!(
            result["runtime_sha256_before"],
            result["runtime_sha256_after"]
        );
        // read-only: the page on disk is untouched
        assert!(std::fs::read_to_string(&page)
            .unwrap()
            .contains("/* old */"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn write_updates_the_page_and_preserves_data() {
        let (root, page) = fixture("write", "<style id=\"bridgeStyles\">/* old */</style>");
        let before = std::fs::read_to_string(&page).unwrap();
        let result = refresh(&root, &page, true).unwrap();
        assert_eq!(result["written"], Value::Bool(true));
        assert_eq!(result["would_change"], Value::Bool(true));

        let after = std::fs::read_to_string(&page).unwrap();
        assert_ne!(before, after);
        assert!(after.contains(CSS), "new css is installed");
        assert!(!after.contains("/* old */"));
        assert!(after.contains("<style id=\"bridgeStyles\">"));
        assert!(!after.contains("</style><style"), "exactly one sheet");
        // legacy shell markup migrated
        assert!(after.contains("<title>Local Box</title>"));
        assert!(after.contains("<h1>Local Box</h1>"));
        assert!(after.contains("title=\"按 exclude.json 重建库页面（约 20 秒）\""));
        assert!(!after.contains("<title>Bridge</title>"));
        // bridge-account.js was inserted after the auth script
        assert!(after.contains(
            "<script src=\"bridge-auth.js\"></script>\n<script src=\"bridge-account.js\"></script>"
        ));
        // runtime data survived verbatim
        let html = &after;
        let blocks = runtime_script_blocks(html);
        assert_eq!(blocks.len(), 1);
        let (_, _, start, end) = blocks[0];
        let values = runtime_values(&html[start..end]).unwrap();
        assert_eq!(values["BUILD"], Value::from(42));
        assert_eq!(
            values["DATA"],
            serde_json::json!({"fav": [{"aweme_id": "1"}, {"aweme_id": "2"}],
                               "like": [{"aweme_id": "3"}], "bin": [], "hot": [{}]})
        );
        assert_eq!(values["PROTOCOL"], Value::from("tiktokbridge:update"));
        // the snapshot token was filled in the JS too
        assert!(after.contains("'快照 2025-01-02 03:04'"));
        assert!(!after.contains("__SNAPSHOT__"));
        // no temp files left behind
        let dir_entries: Vec<String> = std::fs::read_dir(&root)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        assert!(
            !dir_entries.iter().any(|n| n.contains(".tmp")),
            "{dir_entries:?}"
        );

        // A second refresh is a no-op.
        let again = refresh(&root, &page, true).unwrap();
        assert_eq!(again["would_change"], Value::Bool(false));
        assert_eq!(again["written"], Value::Bool(false));
        assert_eq!(again["page_sha256"], result["page_sha256"]);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn anonymous_legacy_style_gets_the_named_sheet_appended() {
        let (root, page) = fixture("anonstyle", "<style>/* legacy anonymous */</style>");
        let result = refresh(&root, &page, true).unwrap();
        assert_eq!(result["written"], Value::Bool(true));
        let after = std::fs::read_to_string(&page).unwrap();
        // The legacy block is preserved verbatim, the current sheet follows it.
        assert!(after.contains(
            "<style>/* legacy anonymous */</style><style id=\"bridgeStyles\">/* new css */"
        ));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn missing_stylesheet_and_missing_auth_script_are_errors() {
        let (root, page) = fixture("nostyle", "");
        let err = refresh(&root, &page, false).unwrap_err();
        assert_eq!(err, "expected an existing frontend stylesheet");

        let (root2, page2) = fixture("noauth", "<style id=\"bridgeStyles\">x</style>");
        let html = std::fs::read_to_string(&page2)
            .unwrap()
            .replace("<script src=\"bridge-auth.js\"></script>", "");
        std::fs::write(&page2, html).unwrap();
        let err = refresh(&root2, &page2, false).unwrap_err();
        assert_eq!(err, "expected existing adjacent private capability script");
        let _ = std::fs::remove_dir_all(&root);
        let _ = std::fs::remove_dir_all(&root2);
    }

    #[test]
    fn inconsistent_snapshots_are_rejected() {
        let (root, page) = fixture("snapshots", "<style id=\"bridgeStyles\">x</style>");
        let html = std::fs::read_to_string(&page)
            .unwrap()
            .replace("'快照 2025-01-02 03:04'", "'快照 2025-01-02 03:05'");
        std::fs::write(&page, html).unwrap();
        let err = refresh(&root, &page, false).unwrap_err();
        assert_eq!(
            err,
            "expected a single consistent existing snapshot timestamp"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn missing_or_duplicate_runtime_script_is_rejected() {
        let root = scratch("noscript");
        install_assets(&root);
        let page = root.join("Bridge.html");
        std::fs::write(
            &page,
            page_html("const OTHER = 1;", "<style id=\"bridgeStyles\">x</style>"),
        )
        .unwrap();
        assert_eq!(
            refresh(&root, &page, false).unwrap_err(),
            "expected one generated runtime script"
        );
        // Two runtime scripts → same complaint.
        let twice = page_html(PAGE_SCRIPT, "<style id=\"bridgeStyles\">x</style>")
            .replace("<body>", "<body><script>const DATA = {};</script>");
        std::fs::write(&page, twice).unwrap();
        assert_eq!(
            refresh(&root, &page, false).unwrap_err(),
            "expected one generated runtime script"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn missing_runtime_constant_is_reported() {
        let root = scratch("noconst");
        install_assets(&root);
        let page = root.join("Bridge.html");
        let broken = PAGE_SCRIPT.replace("const BUILD = 42;\n", "");
        std::fs::write(
            &page,
            page_html(&broken, "<style id=\"bridgeStyles\">x</style>"),
        )
        .unwrap();
        assert_eq!(
            refresh(&root, &page, false).unwrap_err(),
            "expected one runtime constant: BUILD"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn unterminated_runtime_value_is_reported() {
        let root = scratch("badvalue");
        install_assets(&root);
        let page = root.join("Bridge.html");
        let broken = PAGE_SCRIPT.replace("const BUILD = 42;", "const BUILD = 42 ");
        std::fs::write(
            &page,
            page_html(&broken, "<style id=\"bridgeStyles\">x</style>"),
        )
        .unwrap();
        assert_eq!(
            refresh(&root, &page, false).unwrap_err(),
            "invalid runtime constant boundary: BUILD"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn script_terminator_in_assets_is_refused() {
        let root = scratch("terminator");
        install_assets(&root);
        // All five constants present, plus a literal script end tag.
        write_asset(
            &root,
            "bridge.js",
            "const DATA = __DATA__;\nconst BATCH_META = __BATCHES__;\nconst CAT_META = __CATS__;\n\
const PROTOCOL = __PROTOCOL__;\nconst BUILD = __BUILD__;\nconst x = '</script>';\n",
        );
        let page = root.join("Bridge.html");
        std::fs::write(
            &page,
            page_html(PAGE_SCRIPT, "<style id=\"bridgeStyles\">x</style>"),
        )
        .unwrap();
        assert_eq!(
            refresh(&root, &page, false).unwrap_err(),
            "unsafe inline script terminator"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn style_terminator_in_assets_is_refused() {
        let root = scratch("styleterm");
        install_assets(&root);
        write_asset(&root, "bridge.css", "body{} </style>");
        let page = root.join("Bridge.html");
        std::fs::write(
            &page,
            page_html(PAGE_SCRIPT, "<style id=\"bridgeStyles\">x</style>"),
        )
        .unwrap();
        assert_eq!(
            refresh(&root, &page, false).unwrap_err(),
            "unsafe inline style terminator"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn concurrent_page_change_cancels_the_write() {
        let (root, page) = fixture("concurrent", "<style id=\"bridgeStyles\">x</style>");
        let original = std::fs::read(&page).unwrap();
        // Simulate "somebody else rewrote the page" by giving write_page a
        // stale copy of the original bytes.
        let err = write_page(&page, b"new bytes", b"stale original").unwrap_err();
        assert_eq!(err, "page changed concurrently; update cancelled");
        assert_eq!(std::fs::read(&page).unwrap(), original);
        let dir_entries: Vec<String> = std::fs::read_dir(&root)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        assert!(
            !dir_entries.iter().any(|n| n.contains(".tmp")),
            "{dir_entries:?}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn runtime_tokens_are_substituted_in_one_pass() {
        let replacements = vec![
            ("DATA".to_string(), "{\"a\": 1}".to_string()),
            ("SNAPSHOT".to_string(), "2025-01-02 03:04".to_string()),
        ];
        // The replacement text itself contains a token: it must not be re-scanned.
        let source =
            "x = __DATA__; y = '__SNAPSHOT__'; z = __SNAPSHOT__; u = __NOPE__; w = __DATA__";
        let out = substitute_runtime_tokens(source, &replacements);
        assert_eq!(
            out,
            "x = {\"a\": 1}; y = '2025-01-02 03:04'; z = 2025-01-02 03:04; u = __NOPE__; w = {\"a\": 1}"
        );
        // A token that got a value containing __SNAPSHOT__ is not expanded again.
        let tricky = vec![
            ("DATA".to_string(), "__SNAPSHOT__".to_string()),
            ("SNAPSHOT".to_string(), "SN".to_string()),
        ];
        assert_eq!(
            substitute_runtime_tokens("__DATA__", &tricky),
            "__SNAPSHOT__"
        );
    }

    #[test]
    fn python_json_rendering_matches_json_dumps() {
        let value = serde_json::json!({
            "s": "a\"b\\c\n\u{0001}&<>",
            "n": [1, -2, 1.5, 0.0001, 1e30, 1.5e-7, 1234567890123456.0],
            "b": [true, false, null],
            "o": {"k": "v"},
            "e": {}, "ea": []
        });
        let mut out = String::new();
        py_dumps(&value, false, &mut out);
        assert_eq!(
            out,
            r#"{"s": "a\"b\\c\n\u0001&<>", "n": [1, -2, 1.5, 0.0001, 1e+30, 1.5e-07, 1234567890123456.0], "b": [true, false, null], "o": {"k": "v"}, "e": {}, "ea": []}"#
        );
        let mut sorted = String::new();
        py_dumps(&value, true, &mut sorted);
        assert!(sorted.starts_with(r#"{"b": [true, false, null], "e": {}, "ea": [], "n": ["#));
        // … and the sorted form is what the runtime digest hashes.
        let digest = digest(&value);
        assert_eq!(digest.len(), 64);
    }

    #[test]
    fn compact_and_python_styles_agree_on_the_parsed_value() {
        let value = serde_json::json!({"fav": [{"aweme_id": "1", "seq": 3}], "note": "a&b<c>"});
        let compact = script_json(&value, JsonStyle::Compact).unwrap();
        let python = script_json(&value, JsonStyle::Python).unwrap();
        assert_eq!(
            compact,
            r#"{"fav":[{"aweme_id":"1","seq":3}],"note":"a\u0026b\u003cc\u003e"}"#
        );
        assert_eq!(
            python,
            r#"{"fav": [{"aweme_id": "1", "seq": 3}], "note": "a\u0026b\u003cc\u003e"}"#
        );
        assert_eq!(
            serde_json::from_str::<Value>(&compact).unwrap(),
            serde_json::from_str::<Value>(&python).unwrap()
        );
    }

    #[test]
    fn python_style_reproduces_the_original_page_byte_for_byte() {
        // A page written the way the Python builder wrote it can be refreshed
        // with no change at all when the Python JSON style is selected.
        let root = scratch("pystyle");
        install_assets(&root);
        let page = root.join("Bridge.html");
        let assets = frontend::load_assets(&root).unwrap();
        let rendered = substitute_runtime_tokens(
            &assets.js,
            &[
                (
                    "DATA".to_string(),
                    "{\"fav\": [{\"aweme_id\": \"1\"}]}".to_string(),
                ),
                (
                    "BATCHES".to_string(),
                    "{\"fav\": [{\"name\": \"2025Q1\"}]}".to_string(),
                ),
                ("CATS".to_string(), "{}".to_string()),
                (
                    "PROTOCOL".to_string(),
                    "\"tiktokbridge:update\"".to_string(),
                ),
                ("BUILD".to_string(), "42".to_string()),
                ("SNAPSHOT".to_string(), "2025-01-02 03:04".to_string()),
            ],
        );
        // Page shell already "modern": Local Box titles, named stylesheet, both
        // adjacent private scripts — and the script body framed by the newlines
        // that a previous refresh installed.
        let html = format!(
            "<!doctype html>\n<html><head>\n<title>Local Box</title>\n\
<style id=\"bridgeStyles\">{}</style>\n\
<script src=\"bridge-auth.js\"></script>\n<script src=\"bridge-account.js\"></script>\n\
</head>\n<body>\n<span id=\"sub\">快照 2025-01-02 03:04</span>\n\
<script>\n{rendered}\n</script>\n</body></html>\n",
            assets.css
        );
        std::fs::write(&page, &html).unwrap();

        let result = refresh_with(&root, &page, false, JsonStyle::Python).unwrap();
        assert_eq!(result["would_change"], Value::Bool(false), "{result:#}");
        assert_eq!(result["build"], Value::from(42));
        // The compact style (shipped default) reformats the same data.
        let compact = refresh_with(&root, &page, false, JsonStyle::Compact).unwrap();
        assert_eq!(compact["would_change"], Value::Bool(true));
        // … but the runtime values are identical either way.
        assert_eq!(
            compact["runtime_sha256_before"],
            result["runtime_sha256_before"]
        );
        assert_eq!(
            compact["runtime_sha256_after"],
            result["runtime_sha256_after"]
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn runtime_value_comparison_ignores_key_order_like_python_dicts() {
        // `runtime_values(script) != values` in Python compares dicts, which is
        // order-independent; serde_json objects (preserve_order) must behave
        // the same or a refresh could reject an unchanged payload.
        let a: Value =
            serde_json::from_str(r#"{"DATA": {"b": 1, "a": {"y": 1, "x": 2}}}"#).unwrap();
        let b: Value =
            serde_json::from_str(r#"{"DATA": {"a": {"x": 2, "y": 1}, "b": 1}}"#).unwrap();
        assert_eq!(a, b);
        // …while a real difference is still caught.
        let c: Value =
            serde_json::from_str(r#"{"DATA": {"b": 2, "a": {"y": 1, "x": 2}}}"#).unwrap();
        assert_ne!(a, c);
        // The digest, by contrast, is order-insensitive by construction.
        assert_eq!(digest(&a), digest(&b));
    }

    #[test]
    fn shared_helpers_are_used_by_the_digest_and_the_page() {
        // Guard against the two JSON renderings drifting apart on `<`/`&`.
        let value = serde_json::json!({"a": "<script>&</script>"});
        for style in [JsonStyle::Compact, JsonStyle::Python] {
            let text = script_json(&value, style).unwrap();
            assert!(!text.contains("</script"), "{style:?}: {text}");
            assert!(text.contains("\\u003c"), "{style:?}: {text}");
            assert_eq!(serde_json::from_str::<Value>(&text).unwrap(), value);
        }
    }

    // -----------------------------------------------------------------------
    // Real page (`douyin_data/Bridge.html`, ~15 MB) — slow, opt in with
    // `cargo test -p lb-build -- --ignored --nocapture`.
    // -----------------------------------------------------------------------

    fn project_root() -> Option<PathBuf> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(3)?
            .to_path_buf();
        if root.join("douyin_data").join("Bridge.html").is_file() {
            Some(root)
        } else {
            None
        }
    }

    fn python_interpreter(root: &Path) -> Option<PathBuf> {
        for candidate in [
            root.join("venv").join("Scripts").join("python.exe"),
            root.join("venv").join("bin").join("python"),
        ] {
            if candidate.is_file() {
                return Some(candidate);
            }
        }
        None
    }

    /// `refresh_bridge_page.refresh(page, write=False)` on a *copy*, read back
    /// through the Rust JSON parser so the two results can be compared.
    fn python_baseline(root: &Path, page: &Path) -> Option<Value> {
        let python = python_interpreter(root)?;
        let script = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests")
            .join("py_refresh_baseline.py");
        let output = std::process::Command::new(python)
            .arg(&script)
            .arg(page)
            .current_dir(root)
            .output()
            .ok()?;
        if !output.status.success() {
            eprintln!(
                "python baseline failed: {}",
                String::from_utf8_lossy(&output.stderr)
            );
            return None;
        }
        serde_json::from_slice(&output.stdout).ok()
    }

    #[test]
    #[ignore = "reads the 15 MB real page; run with --ignored"]
    fn refresh_real_page_matches_python() {
        let Some(root) = project_root() else {
            eprintln!("skipping: no douyin_data/Bridge.html next to the crate");
            return;
        };
        let source = root.join("douyin_data").join("Bridge.html");
        let scratch = std::env::temp_dir().join(format!("lb-realpage-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&scratch);
        std::fs::create_dir_all(&scratch).unwrap();
        let page = scratch.join("Bridge.html");
        let python_page = scratch.join("Bridge-python.html");
        std::fs::copy(&source, &page).unwrap();
        std::fs::copy(&source, &python_page).unwrap();

        let baseline = python_baseline(&root, &python_page);
        if let Some(baseline) = &baseline {
            println!(
                "python baseline: {}",
                serde_json::to_string(baseline).unwrap()
            );
        } else {
            println!("python baseline: unavailable (no venv python)");
        }

        // 1) Python JSON style — the rendering the original page was written in.
        let started = std::time::Instant::now();
        let py_style = refresh_with_style(&root, &page, false, JsonStyle::Python).unwrap();
        println!(
            "rust python-style refresh: {:?}\n{}",
            started.elapsed(),
            serde_json::to_string(&py_style).unwrap()
        );
        assert_eq!(
            py_style["runtime_sha256_before"],
            py_style["runtime_sha256_after"]
        );

        // 2) Shipped default (lb_core::security::html_json, compact separators).
        let started = std::time::Instant::now();
        let compact = refresh_with_style(&root, &page, false, JsonStyle::Compact).unwrap();
        println!(
            "rust default refresh: {:?}\n{}",
            started.elapsed(),
            serde_json::to_string(&compact).unwrap()
        );
        assert_eq!(
            compact["runtime_sha256_before"],
            compact["runtime_sha256_after"]
        );
        assert_eq!(compact["rows"], py_style["rows"]);
        assert_eq!(compact["build"], py_style["build"]);
        assert_eq!(compact["snapshot"], py_style["snapshot"]);
        assert_eq!(compact["written"], Value::Bool(false), "read-only run");
        // DATA/BUILD are parsed out of the page, not invented.
        assert!(compact["build"].as_i64().unwrap() > 0);
        assert!(compact["rows"]["like"].as_u64().unwrap() > 0);

        if let Some(baseline) = &baseline {
            // Everything that does not depend on JSON whitespace must match the
            // Python original exactly.
            for key in [
                "runtime_sha256_before",
                "runtime_sha256_after",
                "rows",
                "build",
                "snapshot",
            ] {
                assert_eq!(
                    py_style[key], baseline[key],
                    "python-style mismatch on {key}"
                );
            }
            println!(
                "page_sha256  rust(python-style)={}\n             python         ={}\n             equal={}",
                py_style["page_sha256"], baseline["page_sha256"],
                py_style["page_sha256"] == baseline["page_sha256"]
            );
            println!(
                "would_change  rust(python-style)={} python={} rust(default)={}",
                py_style["would_change"], baseline["would_change"], compact["would_change"]
            );
            assert_eq!(
                py_style["page_sha256"], baseline["page_sha256"],
                "python-style refresh must reproduce the Python page byte for byte"
            );
            assert_eq!(py_style["would_change"], baseline["would_change"]);
        }

        // 3) Write round-trip on the copy: the page is rewritten with the
        //    current assets and keeps its runtime data.
        let written = refresh(&root, &page, true).unwrap();
        println!("rust write: {}", serde_json::to_string(&written).unwrap());
        assert_eq!(written["written"], written["would_change"]);
        assert_eq!(
            written["runtime_sha256_before"],
            written["runtime_sha256_after"]
        );
        assert_eq!(written["rows"], compact["rows"]);
        assert_eq!(written["build"], compact["build"]);
        assert_eq!(written["snapshot"], compact["snapshot"]);
        let after = std::fs::read_to_string(&page).unwrap();
        let blocks = runtime_script_blocks(&after);
        assert_eq!(blocks.len(), 1);
        let (_, _, start, end) = blocks[0];
        let values = runtime_values(&after[start..end]).unwrap();
        assert_eq!(values["BUILD"], compact["build"]);
        // The page on disk digests to exactly the same runtime payload.
        assert_eq!(
            digest(&Value::Object(values)),
            written["runtime_sha256_before"].as_str().unwrap()
        );
        // A second write of the same page is a no-op.
        let again = refresh(&root, &page, true).unwrap();
        assert_eq!(again["would_change"], Value::Bool(false));
        assert_eq!(again["written"], Value::Bool(false));
        assert_eq!(again["page_sha256"], written["page_sha256"]);
        let _ = std::fs::remove_dir_all(&scratch);
    }
}
