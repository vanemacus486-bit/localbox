//! Frontend assembly (`bridge_frontend.py`): read `assets/frontend/*` into one
//! HTML template with CSS/JS inlined. Read-only; no library data is touched.

use std::path::Path;

/// CSS/JS sources are always read through Python's text mode, which means
/// universal-newline translation: `\r\n` and a lone `\r` both become `\n`.
/// The real asset files contain CRLF, so this normalisation is required for
/// byte-identical pages (see `refresh`'s `page_sha256`).
fn normalize_newlines(text: &str) -> String {
    if !text.contains('\r') {
        return text.to_string();
    }
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\r' {
            if chars.peek() == Some(&'\n') {
                chars.next();
            }
            out.push('\n');
        } else {
            out.push(ch);
        }
    }
    out
}

/// Read one asset the way `Path.read_text(encoding="utf-8")` does.
fn read_asset(path: &Path) -> Result<String, String> {
    let raw = std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let text = String::from_utf8(raw).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(normalize_newlines(&text))
}

/// Optional progressive modules appended after the base bundle, in this order.
const OPTIONAL_JS: &[&str] = &[
    "playback-tools.js",
    "operations-tools.js",
    "comments.js",
    "player-marks.js",
    "player-frame.js",
    "player-seek.js",
    "player-keys.js",
    "library-author.js",
    "library-classify.js",
    "library-organize.js",
];

#[derive(Debug, Clone)]
pub struct Assets {
    pub css: String,
    pub js: String,
}

/// Directory holding the editable frontend sources for a project root.
pub fn frontend_dir(root: &Path) -> std::path::PathBuf {
    root.join("assets").join("frontend")
}

/// Read base assets and installed progressive modules in the fixed order
/// (`load_assets` in `bridge_frontend.py`).
pub fn load_assets(root: &Path) -> Result<Assets, String> {
    let dir = frontend_dir(root);

    let mut css = read_asset(&dir.join("bridge.css"))?;
    let mut js = vec![
        read_asset(&dir.join("accounts.js"))?,
        read_asset(&dir.join("bridge.js"))?,
    ];

    // Search helpers are needed by the first render in bridge.js.
    let search = dir.join("library-search.js");
    if search.is_file() {
        js.insert(1, read_asset(&search)?);
    }

    let comments_css = dir.join("comments.css");
    if comments_css.is_file() {
        css.push('\n');
        css.push_str(&read_asset(&comments_css)?);
    }

    for name in OPTIONAL_JS {
        let path = dir.join(name);
        if path.is_file() {
            js.push(read_asset(&path)?);
        }
    }

    Ok(Assets {
        css,
        js: js.join("\n"),
    })
}

const TOKEN_CSS: &str = "__BRIDGE_CSS__";
const TOKEN_JS: &str = "__BRIDGE_JS__";

fn count_occurrences(haystack: &str, needle: &str) -> usize {
    if needle.is_empty() {
        return 0;
    }
    haystack.matches(needle).count()
}

/// Replace the two shell tokens in a single pass. Text inserted by a
/// replacement is never re-scanned (same guarantee as Python's
/// `re.sub(callback)`), which matters because the inlined JS/CSS may well
/// contain the literal token strings.
fn substitute_shell_tokens(template: &str, css: &str, js: &str) -> String {
    let mut out = String::with_capacity(template.len() + css.len() + js.len());
    let mut rest = template;
    while let Some(pos) = rest.find("__BRIDGE_") {
        out.push_str(&rest[..pos]);
        let tail = &rest[pos..];
        if let Some(after) = tail.strip_prefix(TOKEN_CSS) {
            out.push_str(css);
            rest = after;
        } else if let Some(after) = tail.strip_prefix(TOKEN_JS) {
            out.push_str(js);
            rest = after;
        } else {
            // Not one of our tokens: copy the prefix and keep scanning.
            out.push_str("__BRIDGE_");
            rest = &tail["__BRIDGE_".len()..];
        }
    }
    out.push_str(rest);
    out
}

/// Return one HTML string with CSS/JS inlined (`load_template`). Must contain
/// exactly one `__BRIDGE_CSS__` and one `__BRIDGE_JS__` token.
pub fn load_template(root: &Path) -> Result<String, String> {
    let dir = frontend_dir(root);
    let template = read_asset(&dir.join("bridge.html"))?;
    for token in [TOKEN_CSS, TOKEN_JS] {
        if count_occurrences(&template, token) != 1 {
            return Err(format!("bridge.html must contain exactly one {token}"));
        }
    }
    let assets = load_assets(root)?;
    Ok(substitute_shell_tokens(&template, &assets.css, &assets.js))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("lb-frontend-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("assets").join("frontend")).unwrap();
        dir
    }

    fn write(root: &Path, name: &str, body: &str) {
        std::fs::write(root.join("assets").join("frontend").join(name), body).unwrap();
    }

    #[test]
    fn assets_keep_the_fixed_module_order() {
        let root = scratch("order");
        write(&root, "bridge.css", "CSS");
        write(&root, "comments.css", "COMMENTS");
        write(&root, "accounts.js", "ACCOUNTS");
        write(&root, "bridge.js", "BRIDGE");
        write(&root, "library-search.js", "SEARCH");
        write(&root, "player-keys.js", "KEYS");
        write(&root, "library-organize.js", "ORGANIZE");
        write(&root, "unrelated.js", "NOPE");

        let assets = load_assets(&root).unwrap();
        assert_eq!(assets.css, "CSS\nCOMMENTS");
        assert_eq!(assets.js, "ACCOUNTS\nSEARCH\nBRIDGE\nKEYS\nORGANIZE");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn optional_modules_are_skipped_when_absent() {
        let root = scratch("minimal");
        write(&root, "bridge.css", "CSS");
        write(&root, "accounts.js", "ACCOUNTS");
        write(&root, "bridge.js", "BRIDGE");
        let assets = load_assets(&root).unwrap();
        assert_eq!(assets.css, "CSS");
        assert_eq!(assets.js, "ACCOUNTS\nBRIDGE");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn missing_base_asset_is_an_error() {
        let root = scratch("missing");
        write(&root, "accounts.js", "ACCOUNTS");
        write(&root, "bridge.js", "BRIDGE");
        assert!(load_assets(&root).is_err());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn crlf_is_normalised_like_python_text_mode() {
        let root = scratch("crlf");
        write(&root, "bridge.css", "a\r\nb\rc\n");
        write(&root, "accounts.js", "x\r\ny");
        write(&root, "bridge.js", "z");
        let assets = load_assets(&root).unwrap();
        assert_eq!(assets.css, "a\nb\nc\n");
        assert_eq!(assets.js, "x\ny\nz");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn template_tokens_are_replaced_once_without_rescanning() {
        let root = scratch("template");
        write(&root, "bridge.css", "/* css __BRIDGE_JS__ */");
        write(&root, "accounts.js", "var a = '__BRIDGE_CSS__';");
        write(&root, "bridge.js", "bridge();");
        write(
            &root,
            "bridge.html",
            "<style>__BRIDGE_CSS__</style><script>__BRIDGE_JS__</script>",
        );
        let html = load_template(&root).unwrap();
        // Inserted CSS still contains the JS token and vice versa: neither was
        // re-scanned, so both survive as literal text.
        assert!(html.contains("/* css __BRIDGE_JS__ */"));
        assert!(html.contains("var a = '__BRIDGE_CSS__';"));
        assert_eq!(
            html,
            "<style>/* css __BRIDGE_JS__ */</style><script>var a = '__BRIDGE_CSS__';\nbridge();</script>"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn template_requires_exactly_one_of_each_token() {
        let root = scratch("tokens");
        write(&root, "bridge.css", "css");
        write(&root, "accounts.js", "a");
        write(&root, "bridge.js", "b");
        for (name, body) in [
            ("none", "<p>no tokens</p>"),
            ("dup_css", "__BRIDGE_CSS____BRIDGE_CSS____BRIDGE_JS__"),
            ("dup_js", "__BRIDGE_CSS____BRIDGE_JS____BRIDGE_JS__"),
            ("no_js", "__BRIDGE_CSS__"),
        ] {
            write(&root, "bridge.html", body);
            assert!(load_template(&root).is_err(), "case {name} should fail");
        }
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn unknown_bridge_tokens_are_left_alone() {
        let root = scratch("unknown");
        write(&root, "bridge.css", "css");
        write(&root, "accounts.js", "a");
        write(&root, "bridge.js", "b");
        write(
            &root,
            "bridge.html",
            "__BRIDGE_CSS__ __BRIDGE_SHELL__ __BRIDGE_ __BRIDGE_JS__",
        );
        let html = load_template(&root).unwrap();
        assert_eq!(html, "css __BRIDGE_SHELL__ __BRIDGE_ a\nb");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn real_assets_assemble() {
        // crate dir → crates → rust → project root
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(3)
            .unwrap()
            .to_path_buf();
        if !root
            .join("assets")
            .join("frontend")
            .join("bridge.html")
            .is_file()
        {
            eprintln!("skipping: no assets/frontend under {}", root.display());
            return;
        }
        let assets = load_assets(&root).unwrap();
        assert!(assets.css.contains("/*"), "css should come from bridge.css");
        assert!(!assets.css.contains('\r'));
        assert!(!assets.js.contains('\r'));
        assert!(assets.js.len() > 300_000);
        let html = load_template(&root).unwrap();
        assert!(!html.contains("__BRIDGE_CSS__"));
        assert!(!html.contains("__BRIDGE_JS__"));
        assert!(html.contains("<style id=\"bridgeStyles\">"));
    }
}
