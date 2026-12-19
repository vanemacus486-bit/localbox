//! Progress image + JSON (`bridge_progress.py`).
//!
//! The page under `file://` cannot fetch local files, but it can load images
//! and read `naturalWidth/Height`. So "how far along is the update" is encoded
//! into the dimensions of `progress.png`:
//!
//! ```text
//! n = stage * 20000 + min(value, 19999)
//! w = 100 + n % 400 ,  h = 100 + (n // 400) % 400
//! ```
//!
//! A parallel structured channel (`progress.json`) carries the same state plus
//! timing/message. Neither channel may ever break a build: every error is
//! swallowed.

use crate::png::encode_png;
use lb_core::jsonio::{publish_text, python_json, read_json};
use serde_json::{Map, Number, Value};
use std::path::Path;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub const STAGE_IDLE: i64 = 0;
pub const STAGE_SESSION: i64 = 1;
pub const STAGE_FAV: i64 = 2;
pub const STAGE_LIKE: i64 = 3;
pub const STAGE_REBUILD: i64 = 4;
pub const STAGE_ERROR: i64 = 5;
pub const STAGE_LIMITED: i64 = 6;
pub const VALUE_MAX: i64 = 19999;

/// The most a `started_at` may be behind `now` before it is treated as stale
/// (a day-old run cannot still be "running").
const STARTED_MAX_AGE: f64 = 86400.0;
/// `message` is truncated to this many characters (Python `str[:240]`).
const MESSAGE_MAX_CHARS: usize = 240;

/// Human label for a stage, in the exact wording the page shows.
pub fn stage_label(stage: i64) -> &'static str {
    match stage.clamp(0, 7) {
        0 => "同步完成",
        1 => "验证登录状态",
        2 => "同步收藏",
        3 => "同步喜欢",
        4 => "补封面与生成页面",
        5 => "同步出错，请查看更新日志",
        6 => "限流等待恢复",
        _ => "正在更新",
    }
}

/// Write `progress.png` (stage/value encoded in the dimensions) and
/// `progress.json` (structured channel). Never fails — progress must never
/// break a build.
pub fn set_stage(data_dir: &Path, account: &str, stage: i64, value: i64, message: Option<&str>) {
    // Two independent channels, each with its own `try: ... except: pass` in
    // the Python original: a failure in one must not stop the other.
    let _ = write_progress_png(data_dir, stage, value);
    let _ = write_progress_json(data_dir, account, stage, value, message);
}

/// `set_stage(STAGE_IDLE, 0)` — the round is over.
pub fn clear(data_dir: &Path, account: &str) {
    set_stage(data_dir, account, STAGE_IDLE, 0, None);
}

/// `n = clamp(stage, 0, 7) * 20000 + clamp(value, 0, 19999)` → image size.
pub fn progress_dimensions(stage: i64, value: i64) -> (u32, u32) {
    let n = stage.clamp(0, 7) * 20000 + value.clamp(0, VALUE_MAX);
    let width = 100 + n % 400;
    let height = 100 + (n / 400) % 400;
    (width as u32, height as u32)
}

fn now_seconds() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or(Duration::ZERO)
        .as_secs_f64()
}

/// Python `round(x, 2)` (ties to even, then the value is stored as a double).
fn round2(value: f64) -> f64 {
    if !value.is_finite() {
        return value;
    }
    (value * 100.0).round_ties_even() / 100.0
}

fn number(value: f64) -> Value {
    match Number::from_f64(value) {
        Some(n) => Value::Number(n),
        None => Value::Null,
    }
}

fn replace_with_retry(from: &Path, to: &Path) -> std::io::Result<()> {
    let mut last = None;
    for attempt in 0..8 {
        match std::fs::rename(from, to) {
            Ok(()) => return Ok(()),
            Err(e) => {
                last = Some(e);
                // Windows: the page may hold the old image open for a moment.
                if attempt < 7 {
                    std::thread::sleep(Duration::from_millis(20 * (attempt + 1) as u64));
                }
            }
        }
    }
    Err(last.unwrap_or_else(|| std::io::Error::other("rename failed")))
}

fn write_progress_png(data_dir: &Path, stage: i64, value: i64) -> std::io::Result<()> {
    let (width, height) = progress_dimensions(stage, value);
    std::fs::create_dir_all(data_dir)?;
    let tmp = data_dir.join("progress.tmp.png");
    std::fs::write(&tmp, encode_png(width, height))?;
    // Atomic replace: the page polls every 2 s and must never see half an image.
    replace_with_retry(&tmp, &data_dir.join("progress.png"))
}

fn write_progress_json(
    data_dir: &Path,
    account: &str,
    stage: i64,
    value: i64,
    message: Option<&str>,
) -> Result<(), String> {
    let stage = stage.clamp(0, 7);
    let now = now_seconds();
    let path = data_dir.join("progress.json");
    // Unreadable/missing/malformed previous state simply means "no history".
    let previous = read_json(&path).ok().flatten();
    let previous = previous.as_ref().and_then(|v| v.as_object());

    let mut started = match previous
        .and_then(|o| o.get("started_at"))
        .and_then(|v| v.as_f64())
    {
        // `started` is kept only when it is a sane, recent, not-in-the-future value.
        Some(started) if started <= now && now - started <= STARTED_MAX_AGE => started,
        _ => now,
    };
    // A finished/failed previous round is terminal; the next round starts fresh.
    let previous_stage = previous
        .and_then(|o| o.get("stage"))
        .and_then(|v| v.as_f64());
    let previous_state = previous
        .and_then(|o| o.get("state"))
        .and_then(|v| v.as_str());
    if matches!(previous_stage, Some(0.0) | Some(5.0))
        || matches!(previous_state, Some("complete") | Some("failed"))
    {
        started = now;
    }

    let state = if stage == 0 {
        "complete"
    } else if stage == 5 {
        "failed"
    } else {
        "running"
    };
    let text = match message {
        Some(m) if !m.is_empty() => m.to_string(),
        _ => stage_label(stage).to_string(),
    };
    let text: String = text.chars().take(MESSAGE_MAX_CHARS).collect();

    let mut map = Map::new();
    map.insert("version".to_string(), Value::from(1));
    map.insert("account".to_string(), Value::from(account.to_string()));
    map.insert("stage".to_string(), Value::from(stage));
    map.insert("state".to_string(), Value::from(state));
    map.insert("count".to_string(), Value::from(value.max(0)));
    map.insert("started_at".to_string(), number(started));
    map.insert("updated_at".to_string(), number(now));
    map.insert("elapsed_seconds".to_string(), number(round2(now - started)));
    map.insert("message".to_string(), Value::from(text));

    // Python uses json.dump default separators (`", "` / `": "`); keep bytes aligned.
    let text = python_json(&Value::Object(map))?;
    publish_text(&path, &text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::png::png_dimensions;
    use std::path::PathBuf;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("lb-progress-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        dir
    }

    #[test]
    fn stage_and_value_encode_into_png_dimensions() {
        let dir = scratch("dims");
        set_stage(&dir, "legacy", STAGE_REBUILD, 1234, None);
        let bytes = std::fs::read(dir.join("progress.png")).unwrap();
        let n = STAGE_REBUILD * 20000 + 1234;
        assert_eq!(
            png_dimensions(&bytes),
            Some((100 + (n % 400) as u32, 100 + ((n / 400) % 400) as u32))
        );
        // The temp file is gone (renamed over progress.png).
        assert!(!dir.join("progress.tmp.png").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn out_of_range_values_are_clamped() {
        let dir = scratch("clamp");
        set_stage(&dir, "legacy", 99, -5, None);
        let bytes = std::fs::read(dir.join("progress.png")).unwrap();
        let n = 7 * 20000;
        assert_eq!(
            png_dimensions(&bytes),
            Some((100 + (n % 400) as u32, 100 + ((n / 400) % 400) as u32))
        );
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(json["stage"], 7);
        assert_eq!(json["count"], 0);
        assert_eq!(json["message"], "正在更新");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn json_channel_has_python_key_order_and_labels() {
        let dir = scratch("json");
        set_stage(&dir, "legacy", STAGE_FAV, 120, None);
        let text = std::fs::read_to_string(dir.join("progress.json")).unwrap();
        assert!(!text.contains('\n'), "progress.json must be one line");
        let keys: Vec<&str> = text
            .split('"')
            .enumerate()
            .filter(|(i, _)| i % 2 == 0)
            .map(|(_, s)| s)
            .collect();
        // crude but sufficient: the key order must be the Python dict order.
        let positions: Vec<usize> = [
            "\"version\"",
            "\"account\"",
            "\"stage\"",
            "\"state\"",
            "\"count\"",
            "\"started_at\"",
            "\"updated_at\"",
            "\"elapsed_seconds\"",
            "\"message\"",
        ]
        .iter()
        .map(|k| text.find(k).unwrap_or(usize::MAX))
        .collect();
        assert!(
            positions.windows(2).all(|w| w[0] < w[1]),
            "order: {positions:?}"
        );
        let _ = keys;
        let json: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(json["version"], 1);
        assert_eq!(json["account"], "legacy");
        assert_eq!(json["stage"], STAGE_FAV);
        assert_eq!(json["state"], "running");
        assert_eq!(json["count"], 120);
        assert_eq!(json["message"], "同步收藏");
        let elapsed = json["elapsed_seconds"].as_f64().unwrap();
        assert!(elapsed >= 0.0 && elapsed < 86400.0);
        // round(now - started, 2) leaves at most two decimals.
        assert!((elapsed * 100.0 - (elapsed * 100.0).round()).abs() < 1e-6);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn states_and_messages_match_python() {
        let dir = scratch("states");
        set_stage(&dir, "acc", STAGE_IDLE, 0, None);
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(json["state"], "complete");
        assert_eq!(json["message"], "同步完成");

        set_stage(&dir, "acc", STAGE_ERROR, 3, None);
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(json["state"], "failed");
        assert_eq!(json["message"], "同步出错，请查看更新日志");

        set_stage(&dir, "acc", STAGE_LIMITED, 3, Some("等 60 秒"));
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(json["state"], "running");
        assert_eq!(json["message"], "等 60 秒");
        assert_eq!(json["stage"], STAGE_LIMITED);

        // Explicit message wins, over-long messages are cut at 240 characters.
        let long = "长".repeat(300);
        set_stage(&dir, "acc", STAGE_LIKE, 1, Some(&long));
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(json["message"].as_str().unwrap().chars().count(), 240);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn started_at_is_carried_across_a_running_round_only() {
        let dir = scratch("started");
        set_stage(&dir, "acc", STAGE_FAV, 1, None);
        let first: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        let started = first["started_at"].as_f64().unwrap();

        // Another running stage keeps the original start time.
        set_stage(&dir, "acc", STAGE_LIKE, 2, None);
        let second: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(second["started_at"].as_f64().unwrap(), started);

        // Finishing (stage 0) resets it, so the next round starts fresh.
        clear(&dir, "acc");
        let idle: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert_eq!(idle["stage"], 0);
        assert_eq!(idle["state"], "complete");
        assert!(idle["started_at"].as_f64().unwrap() >= started);

        set_stage(&dir, "acc", STAGE_SESSION, 0, None);
        let fresh: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert!(fresh["started_at"].as_f64().unwrap() > started);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn stale_or_broken_previous_state_is_ignored() {
        let dir = scratch("broken");
        std::fs::create_dir_all(&dir).unwrap();
        // A start time older than a day is discarded.
        std::fs::write(
            dir.join("progress.json"),
            r#"{"stage": 2, "started_at": 1000.0}"#,
        )
        .unwrap();
        set_stage(&dir, "acc", STAGE_LIKE, 1, None);
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        let now = json["updated_at"].as_f64().unwrap();
        assert!((now - json["started_at"].as_f64().unwrap()).abs() < 2.0);
        assert!(json["elapsed_seconds"].as_f64().unwrap() < 2.0);

        // Garbage / non-numeric start times fall back to "now" too.
        std::fs::write(dir.join("progress.json"), "{not json").unwrap();
        set_stage(&dir, "acc", STAGE_LIKE, 1, None);
        std::fs::write(
            dir.join("progress.json"),
            r#"{"stage": 2, "started_at": "yesterday"}"#,
        )
        .unwrap();
        set_stage(&dir, "acc", STAGE_LIKE, 1, None);
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        assert!(json["updated_at"].as_f64().unwrap() - json["started_at"].as_f64().unwrap() < 2.0);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn failed_round_does_not_leak_elapsed_time_into_next_round() {
        let dir = scratch("failed-restart");
        std::fs::create_dir_all(&dir).unwrap();
        let now = now_seconds();
        std::fs::write(
            dir.join("progress.json"),
            format!(
                r#"{{"stage": 5, "state": "failed", "started_at": {}, "updated_at": {}}}"#,
                now - 1200.0,
                now - 1000.0
            ),
        )
        .unwrap();
        set_stage(&dir, "acc", STAGE_SESSION, 0, None);
        let json: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.join("progress.json")).unwrap())
                .unwrap();
        let elapsed = json["updated_at"].as_f64().unwrap() - json["started_at"].as_f64().unwrap();
        assert!(elapsed < 2.0, "stale elapsed leaked: {elapsed}");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn json_channel_uses_python_separators() {
        let dir = scratch("spacing");
        set_stage(&dir, "acc", STAGE_FAV, 120, None);
        let text = std::fs::read_to_string(dir.join("progress.json")).unwrap();
        assert!(text.contains("\"stage\": 2"), "{text}");
        assert!(text.contains("\"count\": 120"), "{text}");
        assert!(text.contains("\"message\": \"同步收藏\""), "{text}");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn set_stage_never_fails_on_unwritable_target() {
        // A path that cannot be a directory: the function must still return.
        let blocked = std::env::temp_dir().join(format!("lb-progress-file-{}", std::process::id()));
        let _ = std::fs::write(&blocked, b"x");
        set_stage(&blocked, "acc", STAGE_REBUILD, 10, None);
        let _ = std::fs::remove_file(&blocked);
    }
}
