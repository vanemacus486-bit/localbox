//! Small side-effect-free boundaries shared by the builder and local services
//! (port of `bridge_security.py`).

use serde_json::Value;
use std::path::{Path, PathBuf};

/// Runtime tokens substituted once into the page template.
pub const RUNTIME_TOKENS: &[&str] = &[
    "DATA", "BATCHES", "CATS", "PROTOCOL", "BUILD", "SHELL", "SNAPSHOT", "FAVICON", "MARK",
];

/// `[0-9]{1,24}` — the only aweme id form accepted anywhere.
pub fn aweme_id(value: &str) -> Result<String, String> {
    let ok = !value.is_empty() && value.len() <= 24 && value.bytes().all(|b| b.is_ascii_digit());
    if ok {
        Ok(value.to_string())
    } else {
        Err("invalid aweme_id".into())
    }
}

/// JSON that is safe inside an HTML `<script>` element (including literal end tags).
/// Uses Python's `json.dumps(..., ensure_ascii=False)` separators for byte parity.
pub fn html_json(value: &Value) -> Result<String, String> {
    let text = crate::jsonio::python_json(value)?;
    Ok(text
        .replace('&', "\\u0026")
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029"))
}

/// Substitute original template tokens once; inserted data is never re-scanned.
pub fn render_page(
    template: &str,
    values: &std::collections::HashMap<&str, String>,
) -> Result<String, String> {
    let bytes = template.as_bytes();
    let mut out = String::with_capacity(template.len() + 1024);
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'_' && i + 1 < bytes.len() && bytes[i + 1] == b'_' {
            if let Some(end) = template[i + 2..].find("__") {
                let name = &template[i + 2..i + 2 + end];
                if RUNTIME_TOKENS.contains(&name) {
                    let value = values
                        .get(name)
                        .ok_or_else(|| format!("missing runtime token value: {name}"))?;
                    out.push_str(value);
                    i = i + 2 + end + 2;
                    continue;
                }
            }
        }
        let ch = template[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    Ok(out)
}

/// `covers/<aweme_id>.jpg`, confined to the covers directory.
pub fn cover_path(directory: &Path, value: &str) -> Result<PathBuf, String> {
    let id = aweme_id(value)?;
    let name = format!("{id}.jpg");
    let target = directory.join(&name);
    if target.parent() != Some(directory) {
        return Err("cover path escapes directory".into());
    }
    Ok(target)
}

const MEDIA_DOMAINS: &[&str] = &[
    "douyin.com",
    "douyinvod.com",
    "douyinpic.com",
    "byteimg.com",
    "ibytedtos.com",
    "pstatp.com",
    "snssdk.com",
    "bdxiguaimg.com",
];

/// Only HTTPS Douyin/ByteDance CDN names, including redirect destinations.
pub fn media_url(value: &str) -> Result<(), String> {
    let url = url::Url::parse(value).map_err(|_| "untrusted media URL".to_string())?;
    if url.scheme() != "https" || !url.username().is_empty() || url.password().is_some() {
        return Err("untrusted media URL".into());
    }
    if url.port().is_some() && url.port() != Some(443) {
        return Err("untrusted media URL".into());
    }
    let host = url.host_str().unwrap_or("").to_ascii_lowercase();
    let allowed = MEDIA_DOMAINS
        .iter()
        .any(|d| host == *d || host.ends_with(&format!(".{d}")));
    if !allowed {
        return Err("untrusted media URL".into());
    }
    Ok(())
}

pub const MAX_COVER_BYTES: usize = 5 * 1024 * 1024;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn aweme_id_accepts_digits_only() {
        assert_eq!(aweme_id("123").unwrap(), "123");
        assert!(aweme_id("12a").is_err());
        assert!(aweme_id("").is_err());
        assert!(aweme_id(&"1".repeat(25)).is_err());
    }

    #[test]
    fn html_json_escapes_script_breakers() {
        let v = serde_json::json!({"a": "</script>&<b>"});
        let out = html_json(&v).unwrap();
        assert!(!out.contains("</script>"));
        assert!(out.contains("\\u003c/script\\u003e"));
        assert!(out.contains("\\u0026"));
    }

    #[test]
    fn render_page_replaces_known_tokens_once() {
        let mut vals = std::collections::HashMap::new();
        vals.insert("BUILD", "7".to_string());
        vals.insert("MARK", "<svg/>".to_string());
        let tpl = "x=__BUILD__; m=__MARK__; unknown=__NOPE__; __BUILD__";
        let out = render_page(tpl, &vals).unwrap();
        assert_eq!(out, "x=7; m=<svg/>; unknown=__NOPE__; 7");
    }

    #[test]
    fn media_url_allowlist() {
        assert!(media_url("https://v11-weba.douyinvod.com/abc").is_ok());
        assert!(media_url("http://v11-weba.douyinvod.com/abc").is_err());
        assert!(media_url("https://evil.com/abc").is_err());
        assert!(media_url("https://douyin.com.evil.com/x").is_err());
        assert!(media_url("https://user:pw@v11-weba.douyinvod.com/x").is_err());
    }
}
