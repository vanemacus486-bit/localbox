//! Cover downloading (`fetch_covers` in `douyin_lib.py` + `download_cover` in
//! `bridge_security.py`).
//!
//! Rules kept from the Python tree:
//!   * every URL — including each redirect destination — is validated with
//!     `lb_core::security::media_url` *before* a request is sent;
//!   * the body is capped at `MAX_COVER_BYTES` while streaming;
//!   * the response must be `200`, `image/*`, and larger than 500 bytes;
//!   * three attempts per cover with 0 / 1.5 / 4 s back-off, then one retry
//!     round of the failures 20 s later;
//!   * failures are remembered in `covers_failed.json` so a signed, expired
//!     cover URL is not re-fetched on every single rebuild.
//!
//! Transport differences from the Python tree (documented, not accidental):
//! the Python version used `curl_cffi` with `impersonate="chrome"` and the
//! `net_gate.curl_proxies()` proxy list. Here `reqwest` (rustls) is used; it
//! picks up `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`/`NO_PROXY` from the
//! environment itself, and a plain TLS fingerprint is sent instead of a Chrome
//! one. The validation rules above (URL allow-list, size caps, status/type
//! checks) are identical, so an untrusted host never even opens a socket.

use crate::progress;
use indexmap::IndexMap;
use lb_core::jsonio::atomic_json;
use lb_core::security::{cover_path, media_url, MAX_COVER_BYTES};
use reqwest::blocking::Client;
use reqwest::blocking::Response;
use reqwest::redirect::Policy;
use serde_json::{Map, Value};
use std::io::Read;
use std::path::Path;
use std::time::Duration;

/// Pause before each download attempt (the first one is immediate).
const ATTEMPT_DELAYS: [f64; 3] = [0.0, 1.5, 4.0];
/// Pause before the retry round (DNS/network hiccups need time to settle).
const ROUND_DELAY_SECS: f64 = 20.0;
const REQUEST_TIMEOUT_SECS: u64 = 25;
const MAX_REDIRECTS: usize = 4;
const MIN_COVER_BYTES: usize = 500;
const DEFAULT_WORKERS: usize = 6;
const READ_CHUNK: usize = 64 * 1024;
const REDIRECT_STATUSES: [u16; 5] = [301, 302, 303, 307, 308];

/// Python-shaped error: `"<TypeName> <message>"` so the failure strings kept in
/// `covers_failed.json` keep the shape the Python tree wrote.
#[derive(Debug, Clone)]
struct CoverError {
    kind: &'static str,
    detail: String,
}

impl CoverError {
    fn value(detail: impl Into<String>) -> Self {
        CoverError {
            kind: "ValueError",
            detail: detail.into(),
        }
    }

    fn request(detail: impl Into<String>) -> Self {
        CoverError {
            kind: "RequestError",
            detail: detail.into(),
        }
    }

    fn os(detail: impl Into<String>) -> Self {
        CoverError {
            kind: "OSError",
            detail: detail.into(),
        }
    }

    fn describe(&self) -> String {
        format!("{} {}", self.kind, self.detail)
    }
}

/// Tunables that tests override (production uses the Python values).
#[derive(Debug, Clone, Copy)]
struct RetryPolicy {
    attempt_delays: [f64; 3],
    round_delay: f64,
}

impl Default for RetryPolicy {
    fn default() -> Self {
        RetryPolicy {
            attempt_delays: ATTEMPT_DELAYS,
            round_delay: ROUND_DELAY_SECS,
        }
    }
}

/// One cover fetch: returns the image bytes or a Python-shaped error.
type FetchFn<'a> = &'a (dyn Fn(&str) -> Result<Vec<u8>, CoverError> + Sync);

fn sleep_secs(seconds: f64) {
    if seconds > 0.0 {
        std::thread::sleep(Duration::from_secs_f64(seconds));
    }
}

fn build_client() -> Result<Client, CoverError> {
    Client::builder()
        // Redirects are followed by hand so each hop can be validated.
        .redirect(Policy::none())
        .timeout(Duration::from_secs(REQUEST_TIMEOUT_SECS))
        .build()
        .map_err(|e| CoverError::request(e.to_string()))
}

/// `urllib.parse.urljoin(base, location)` for redirect targets: relative
/// locations are resolved against the URL that produced them, and the result
/// is validated by the caller on the next loop iteration.
fn resolve_location(base: &str, location: &str) -> Result<String, CoverError> {
    let base_url = url::Url::parse(base).map_err(|_| CoverError::value("untrusted media URL"))?;
    let next = base_url
        .join(location)
        .map_err(|_| CoverError::value("missing media redirect location"))?;
    Ok(next.to_string())
}

/// Validate each HTTPS redirect before sending a request; caller closes result.
fn open_media(client: &Client, url: &str) -> Result<Response, CoverError> {
    let mut current = url.to_string();
    for _ in 0..MAX_REDIRECTS {
        media_url(&current).map_err(CoverError::value)?;
        let response = client
            .get(&current)
            .send()
            .map_err(|e| CoverError::request(e.without_url().to_string()))?;
        let status = response.status().as_u16();
        if !REDIRECT_STATUSES.contains(&status) {
            return Ok(response);
        }
        let location = response
            .headers()
            .get("location")
            .and_then(|value| value.to_str().ok())
            .unwrap_or("")
            .to_string();
        drop(response);
        if location.is_empty() {
            return Err(CoverError::value("missing media redirect location"));
        }
        current = resolve_location(&current, &location)?;
    }
    Err(CoverError::value("too many media redirects"))
}

/// Fetch one cover image, enforcing the size/type/status rules.
fn download_cover(client: &Client, url: &str) -> Result<Vec<u8>, CoverError> {
    let mut response = open_media(client, url)?;
    if response.status().as_u16() != 200 {
        return Err(CoverError::value("cover HTTP status"));
    }
    let kind = response
        .headers()
        .get("content-type")
        .and_then(|value| value.to_str().ok())
        .unwrap_or("")
        .to_ascii_lowercase();
    if !kind.starts_with("image/") {
        return Err(CoverError::value("cover is not an image"));
    }
    if let Some(raw_length) = response.headers().get("content-length") {
        let declared = raw_length
            .to_str()
            .ok()
            .and_then(|text| text.trim().parse::<u64>().ok())
            .ok_or_else(|| CoverError::value("invalid cover content length"))?;
        if declared > MAX_COVER_BYTES as u64 {
            return Err(CoverError::value("cover too large"));
        }
    }
    let mut result: Vec<u8> = Vec::new();
    let mut chunk = [0u8; READ_CHUNK];
    loop {
        let read = response
            .read(&mut chunk)
            .map_err(|e| CoverError::request(e.to_string()))?;
        if read == 0 {
            break;
        }
        if result.len() + read > MAX_COVER_BYTES {
            return Err(CoverError::value("cover too large"));
        }
        result.extend_from_slice(&chunk[..read]);
    }
    if result.len() <= MIN_COVER_BYTES {
        return Err(CoverError::value("cover too small"));
    }
    Ok(result)
}

/// One cover, three attempts. `None` means the file is on disk.
fn fetch_one(
    fetch: FetchFn<'_>,
    covers: &Path,
    id: &str,
    cover_url: &str,
    delays: &[f64; 3],
) -> Option<String> {
    let path = match cover_path(covers, id) {
        Ok(path) => path,
        Err(err) => return Some(format!("{id} ValueError {err}")),
    };
    let mut err = String::from("?");
    for delay in delays {
        sleep_secs(*delay);
        let outcome = fetch(cover_url).and_then(|bytes| {
            crate::cover_optimize::store_cover_download(&path, &bytes).map_err(CoverError::os)
        });
        match outcome {
            Ok(()) => return None,
            Err(e) => err = e.describe(),
        }
    }
    Some(format!("{id} {err}"))
}

fn exists(path: &Path) -> bool {
    std::fs::metadata(path).is_ok()
}

fn exists_nonempty(path: &Path) -> bool {
    std::fs::metadata(path)
        .map(|m| m.len() > 0)
        .unwrap_or(false)
}

/// Python's `round(100 * a / b)`.
fn percent(numerator: usize, denominator: usize) -> i64 {
    (100.0 * numerator as f64 / denominator as f64).round_ties_even() as i64
}

/// Read `covers_failed.json` (`{aweme_id: "<error>"}`); anything unreadable or
/// not an object counts as "nothing known".
fn read_failed_log(path: &Path) -> Map<String, Value> {
    match lb_core::jsonio::read_json(path) {
        Ok(Some(Value::Object(map))) => map,
        _ => Map::new(),
    }
}

/// Download missing covers for `(aweme_id, cover_url)` pairs into
/// `<data_dir>/covers/<id>.jpg`, honouring `covers_failed.json`, validating
/// every URL/redirect with `lb_core::security::media_url`, reporting progress
/// via `progress::set_stage(data_dir, account, STAGE_REBUILD, pct, None)`.
/// Returns the failure descriptions (`"<id> <error>"`).
pub fn fetch_covers(
    data_dir: &Path,
    account: &str,
    rows: &[(String, String)],
    workers: usize,
) -> Vec<String> {
    fetch_covers_with(
        data_dir,
        account,
        rows,
        workers,
        RetryPolicy::default(),
        None,
    )
}

fn fetch_covers_with(
    data_dir: &Path,
    account: &str,
    rows: &[(String, String)],
    workers: usize,
    policy: RetryPolicy,
    fetcher: Option<FetchFn<'_>>,
) -> Vec<String> {
    let covers = data_dir.join("covers");
    let _ = std::fs::create_dir_all(&covers);
    let failed_log = data_dir.join("covers_failed.json");
    let known_bad = read_failed_log(&failed_log);

    // Which covers still need to be fetched, and how many dead links are known.
    let mut todo: Vec<(String, String)> = Vec::new();
    let mut skipped = 0usize;
    let mut invalid = 0usize;
    for (id, cover_url) in rows {
        if cover_url.is_empty() {
            continue;
        }
        let path = match cover_path(&covers, id) {
            Ok(path) => path,
            Err(_) => {
                // Python raises out of fetch_covers here; we keep the build
                // alive and simply never try an id that cannot be a file name.
                invalid += 1;
                continue;
            }
        };
        let known = known_bad.contains_key(id);
        let missing = !exists(&path);
        if known && missing {
            skipped += 1;
        }
        if (missing || !exists_nonempty(&path)) && !known {
            todo.push((id.clone(), cover_url.clone()));
        }
    }
    if invalid > 0 {
        println!("封面: 跳过 {invalid} 条非法 aweme_id");
    }

    let have0 = rows
        .len()
        .saturating_sub(todo.len())
        .saturating_sub(skipped);
    println!(
        "封面: {} 张已有，{} 张要下，{} 张已知死链跳过",
        have0,
        todo.len(),
        skipped
    );
    let total_rows = rows.len().max(1);
    // Full rebuilds run over 20k+ covers, which overflows the progress image
    // encoding, so this stage reports a percentage instead of a count.
    progress::set_stage(
        data_dir,
        account,
        progress::STAGE_REBUILD,
        percent(have0, total_rows),
        None,
    );

    let client = if fetcher.is_none() {
        match build_client() {
            Ok(client) => Some(client),
            Err(e) => {
                println!("封面: {}", e.describe());
                None
            }
        }
    } else {
        None
    };
    let fetch: FetchFn<'_> = &|url: &str| match fetcher {
        Some(fetch) => fetch(url),
        None => match &client {
            Some(client) => download_cover(client, url),
            None => Err(CoverError::request("http client unavailable")),
        },
    };

    let threads = if workers == 0 {
        DEFAULT_WORKERS
    } else {
        workers
    };
    let mut bad: IndexMap<String, String> = IndexMap::new();

    run_batch(
        fetch, &covers, &todo, threads, &policy, &mut bad, have0, total_rows, data_dir, account, "",
    );

    // A whole first round failing on DNS/network jitter is common: wait 20 s
    // and try exactly the same rows again.
    if !bad.is_empty() {
        let retry: Vec<(String, String)> = todo
            .iter()
            .filter(|(id, _)| bad.contains_key(id))
            .cloned()
            .collect();
        println!(">>> 首轮失败 {} 张，隔 20 秒重试一遍…", retry.len());
        bad.clear();
        sleep_secs(policy.round_delay);
        run_batch(
            fetch,
            &covers,
            &retry,
            threads,
            &policy,
            &mut bad,
            have0,
            total_rows,
            data_dir,
            account,
            "（重试）",
        );
    }

    let have = rows
        .iter()
        .filter(|(id, _)| cover_path(&covers, id).map(|p| exists(&p)).unwrap_or(false))
        .count();
    println!("封面就绪 {}/{}", have, rows.len());
    if !bad.is_empty() {
        println!(
            "失败 {} 张（已记进 covers_failed.json，下次不再重试；网页自动回退在线封面）:",
            bad.len()
        );
        for failure in bad.values().take(10) {
            println!("  {}", failure);
        }
    }

    // Only ever additive: ids that now have a cover leave the cache (so a new
    // URL is retried later), new failures join it.
    let mut next_known: Map<String, Value> = Map::new();
    for (id, value) in known_bad.iter() {
        let still_missing = cover_path(&covers, id).map(|p| !exists(&p)).unwrap_or(true);
        if still_missing {
            next_known.insert(id.clone(), value.clone());
        }
    }
    for (id, failure) in bad.iter() {
        next_known.insert(id.clone(), Value::String(failure.clone()));
    }
    let _ = atomic_json(&failed_log, &Value::Object(next_known));

    bad.values().cloned().collect()
}

#[allow(clippy::too_many_arguments)]
fn run_batch(
    fetch: FetchFn<'_>,
    covers: &Path,
    batch: &[(String, String)],
    threads: usize,
    policy: &RetryPolicy,
    bad: &mut IndexMap<String, String>,
    have0: usize,
    total_rows: usize,
    data_dir: &Path,
    account: &str,
    label: &str,
) {
    if batch.is_empty() {
        return;
    }
    let workers = threads.max(1).min(batch.len());
    let next = std::sync::atomic::AtomicUsize::new(0);
    let (sender, receiver) = std::sync::mpsc::channel::<Option<String>>();

    std::thread::scope(|scope| {
        for _ in 0..workers {
            let sender = sender.clone();
            let next = &next;
            scope.spawn(move || loop {
                let index = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                let Some((id, cover_url)) = batch.get(index) else {
                    break;
                };
                let result = fetch_one(fetch, covers, id, cover_url, &policy.attempt_delays);
                if sender.send(result).is_err() {
                    break;
                }
            });
        }
        drop(sender);

        let mut done = 0usize;
        while let Ok(result) = receiver.recv() {
            done += 1;
            if let Some(failure) = result {
                // Python keys the dict on the first whitespace-delimited token.
                let key = failure.split_whitespace().next().unwrap_or("").to_string();
                bad.insert(key, failure);
            }
            if done % 20 == 0 {
                progress::set_stage(
                    data_dir,
                    account,
                    progress::STAGE_REBUILD,
                    percent(have0 + done, total_rows),
                    None,
                );
            }
            if done % 100 == 0 {
                println!("  ... {}/{}{}", done, batch.len(), label);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("lb-covers-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    /// No delays: these tests exercise bookkeeping, not back-off.
    const FAST: RetryPolicy = RetryPolicy {
        attempt_delays: [0.0, 0.0, 0.0],
        round_delay: 0.0,
    };

    fn row(id: &str, url: &str) -> (String, String) {
        (id.to_string(), url.to_string())
    }

    fn progress_dims(data_dir: &Path) -> (u32, u32) {
        let bytes = std::fs::read(data_dir.join("progress.png")).unwrap();
        crate::png::png_dimensions(&bytes).unwrap()
    }

    fn stage_dims(pct: i64) -> (u32, u32) {
        let n = progress::STAGE_REBUILD * 20000 + pct;
        (100 + (n % 400) as u32, 100 + ((n / 400) % 400) as u32)
    }

    /// Stub transport: rejects like the URL guard, never touches the network.
    fn refusing(_url: &str) -> Result<Vec<u8>, CoverError> {
        Err(CoverError::value("untrusted media URL"))
    }

    #[test]
    fn existing_and_empty_covers_are_counted_correctly() {
        let dir = scratch("counting");
        let covers = dir.join("covers");
        std::fs::create_dir_all(&covers).unwrap();
        std::fs::write(covers.join("111.jpg"), vec![7u8; 900]).unwrap(); // present
        std::fs::write(covers.join("222.jpg"), Vec::<u8>::new()).unwrap(); // empty → todo
        std::fs::write(covers.join("444.jpg"), vec![7u8; 700]).unwrap(); // known bad but present
        std::fs::write(
            dir.join("covers_failed.json"),
            r#"{"333": "333 TypeError dead", "444": "444 TypeError dead"}"#,
        )
        .unwrap();

        let rows = vec![
            row("111", "https://v11-weba.douyinvod.com/a"),
            row("222", "https://v11-weba.douyinvod.com/b"),
            row("333", "https://v11-weba.douyinvod.com/c"), // known bad + missing → skipped
            row("444", "https://v11-weba.douyinvod.com/d"), // known bad but file exists
            row("555", ""),                                 // no url → ignored
        ];
        let failures = fetch_covers_with(&dir, "acc", &rows, 2, FAST, Some(&refusing));
        // Only 222 was attempted.
        assert_eq!(failures.len(), 1, "{failures:?}");
        assert!(failures[0].starts_with("222 "), "{failures:?}");
        assert!(failures[0].contains("ValueError untrusted media URL"));

        // have0 = 5 rows - 1 todo - 1 skipped = 3 → 60%
        assert_eq!(progress_dims(&dir), stage_dims(60));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn successful_downloads_land_on_disk_and_clear_the_failure_log() {
        let dir = scratch("download");
        std::fs::write(
            dir.join("covers_failed.json"),
            r#"{"700": "700 TypeError old dead link"}"#,
        )
        .unwrap();
        let rows = vec![row("700", "https://v11-weba.douyinvod.com/a.jpg")];
        let calls = Arc::new(AtomicUsize::new(0));
        let fetcher_calls = Arc::clone(&calls);
        let fetch = move |_url: &str| -> Result<Vec<u8>, CoverError> {
            fetcher_calls.fetch_add(1, Ordering::SeqCst);
            Ok(vec![3u8; 900])
        };
        // 700 is in known_bad and its file is missing → skipped, not fetched.
        let failures = fetch_covers_with(&dir, "acc", &rows, 2, FAST, Some(&fetch));
        assert!(failures.is_empty());
        assert_eq!(calls.load(Ordering::SeqCst), 0);
        // The log keeps the entry because the cover is still missing.
        assert!(read_failed_log(&dir.join("covers_failed.json")).contains_key("700"));

        // Once the log is cleared the same row is fetched and written.
        std::fs::remove_file(dir.join("covers_failed.json")).unwrap();
        let failures = fetch_covers_with(&dir, "acc", &rows, 2, FAST, Some(&fetch));
        assert!(failures.is_empty(), "{failures:?}");
        assert_eq!(calls.load(Ordering::SeqCst), 1);
        let bytes = std::fs::read(dir.join("covers").join("700.jpg")).unwrap();
        assert_eq!(bytes.len(), 900);
        // A cover that exists leaves the failure log on the next round.
        let log = read_failed_log(&dir.join("covers_failed.json"));
        assert!(!log.contains_key("700"));
        // 0 of 1 rows had a cover when the run started, and one download is
        // below the 20-item checkpoint: the image still says 0%.
        assert_eq!(progress_dims(&dir), stage_dims(0));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn three_attempts_then_one_retry_round() {
        let dir = scratch("attempts");
        let rows = vec![row("900", "https://v11-weba.douyinvod.com/a.jpg")];
        let calls = Arc::new(AtomicUsize::new(0));
        let counter = Arc::clone(&calls);
        let fetch = move |_url: &str| -> Result<Vec<u8>, CoverError> {
            counter.fetch_add(1, Ordering::SeqCst);
            Err(CoverError::value("cover HTTP status"))
        };
        let failures = fetch_covers_with(&dir, "acc", &rows, 1, FAST, Some(&fetch));
        // 3 attempts in round one + 3 in the retry round.
        assert_eq!(calls.load(Ordering::SeqCst), 6);
        assert_eq!(failures.len(), 1);
        assert_eq!(failures[0], "900 ValueError cover HTTP status");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn partial_failures_are_retried_once_and_reported() {
        let dir = scratch("partial");
        // Two rows (x5, x12) are dead links; the retry round cannot save them
        // and everything else must land on disk.
        let rows: Vec<(String, String)> = (0..25)
            .map(|i| {
                row(
                    &format!("{}", 1000 + i),
                    &format!("https://v11-weba.douyinvod.com/x{i}.jpg"),
                )
            })
            .collect();
        let fetch = |url: &str| -> Result<Vec<u8>, CoverError> {
            if url.ends_with("/x5.jpg") || url.ends_with("/x12.jpg") {
                Err(CoverError::value("cover too small"))
            } else {
                Ok(vec![1u8; 600])
            }
        };
        let failures = fetch_covers_with(&dir, "acc", &rows, 3, FAST, Some(&fetch));
        assert_eq!(failures.len(), 2, "{failures:?}");
        let mut ids: Vec<&str> = failures
            .iter()
            .map(|f| f.split_whitespace().next().unwrap())
            .collect();
        ids.sort();
        assert_eq!(ids, vec!["1005", "1012"]);
        let have = std::fs::read_dir(dir.join("covers")).unwrap().count();
        assert_eq!(have, 23);
        assert_eq!(have + failures.len(), rows.len());
        for failure in &failures {
            let id = failure.split_whitespace().next().unwrap();
            assert!(!dir.join("covers").join(format!("{id}.jpg")).exists());
            assert!(read_failed_log(&dir.join("covers_failed.json")).contains_key(id));
        }
        // 20 of 25 downloaded in the first round → the last checkpoint says 80%.
        assert_eq!(progress_dims(&dir), stage_dims(80));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn non_douyin_urls_are_rejected_by_the_real_url_guard() {
        let dir = scratch("urls");
        let rows = vec![
            row("900", "http://v11-weba.douyinvod.com/insecure"),
            row("901", "https://evil.example.com/x.jpg"),
            row("902", "not a url"),
        ];
        // No stub: the real download path must reject all three without ever
        // opening a socket (media_url is checked before the request is built).
        let failures = fetch_covers_with(&dir, "acc", &rows, 3, FAST, None);
        assert_eq!(failures.len(), 3, "{failures:?}");
        for id in ["900", "901", "902"] {
            let line = failures
                .iter()
                .find(|f| f.starts_with(&format!("{id} ")))
                .unwrap_or_else(|| panic!("missing failure for {id}"));
            assert!(line.contains("ValueError untrusted media URL"), "{line}");
        }
        assert!(!dir.join("covers").join("900.jpg").exists());
        let log = read_failed_log(&dir.join("covers_failed.json"));
        assert_eq!(log.len(), 3);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn known_bad_entries_without_a_cover_survive_and_downloaded_ones_are_dropped() {
        let dir = scratch("log");
        let covers = dir.join("covers");
        std::fs::create_dir_all(&covers).unwrap();
        std::fs::write(covers.join("777.jpg"), vec![1u8; 800]).unwrap();
        std::fs::write(
            dir.join("covers_failed.json"),
            r#"{"777": "stale error", "888": "still dead"}"#,
        )
        .unwrap();
        let rows = vec![row("999", "https://evil.example.com/x.jpg")];
        let failures = fetch_covers_with(&dir, "acc", &rows, 1, FAST, Some(&refusing));
        assert_eq!(failures.len(), 1);

        let log = read_failed_log(&dir.join("covers_failed.json"));
        assert!(!log.contains_key("777"), "777 has a cover now → dropped");
        assert_eq!(log["888"], "still dead");
        assert!(log["999"].as_str().unwrap().contains("untrusted media URL"));
        // indent=1 Python-style layout, values kept verbatim.
        let text = std::fs::read_to_string(dir.join("covers_failed.json")).unwrap();
        assert!(text.contains("\n "), "{text}");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn corrupted_failure_log_is_treated_as_empty() {
        let dir = scratch("corrupt");
        std::fs::write(dir.join("covers_failed.json"), "[1, 2, 3]").unwrap();
        let rows = vec![row("1", "https://v11-weba.douyinvod.com/a")];
        let failures = fetch_covers_with(&dir, "acc", &rows, 1, FAST, Some(&refusing));
        assert_eq!(failures.len(), 1);
        assert!(read_failed_log(&dir.join("covers_failed.json")).contains_key("1"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn nothing_to_do_still_reports_progress() {
        let dir = scratch("nothing");
        let covers = dir.join("covers");
        std::fs::create_dir_all(&covers).unwrap();
        std::fs::write(covers.join("1.jpg"), vec![1u8; 800]).unwrap();
        let rows = vec![row("1", "https://v11-weba.douyinvod.com/a")];
        let failures = fetch_covers_with(&dir, "acc", &rows, 4, FAST, Some(&refusing));
        assert!(failures.is_empty());
        assert_eq!(progress_dims(&dir), stage_dims(100));
        let log = read_failed_log(&dir.join("covers_failed.json"));
        assert!(log.is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn progress_checkpoint_every_twenty_downloads() {
        let dir = scratch("checkpoint");
        // 40 rows that all fail: 2 checkpoints (20, 40) + the retry round.
        let rows: Vec<(String, String)> = (0..40)
            .map(|i| {
                row(
                    &format!("{}", 2000 + i),
                    "https://v11-weba.douyinvod.com/x.jpg",
                )
            })
            .collect();
        let fetch = |_url: &str| -> Result<Vec<u8>, CoverError> {
            Err(CoverError::value("cover HTTP status"))
        };
        let failures = fetch_covers_with(&dir, "acc", &rows, 1, FAST, Some(&fetch));
        assert_eq!(failures.len(), 40);
        // 0 have0 → the last checkpoint of the first round is 100%.
        assert_eq!(progress_dims(&dir), stage_dims(100));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn invalid_ids_never_panic_and_are_not_recorded() {
        let dir = scratch("invalid");
        let rows = vec![row("not-an-id", "https://v11-weba.douyinvod.com/a")];
        let failures = fetch_covers_with(&dir, "acc", &rows, 1, FAST, Some(&refusing));
        assert!(failures.is_empty(), "{failures:?}");
        assert!(read_failed_log(&dir.join("covers_failed.json")).is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn redirect_targets_are_resolved_and_validated() {
        // Relative locations resolve against the URL that produced them …
        assert_eq!(
            resolve_location("https://v11-weba.douyinvod.com/a/b.jpg", "/c/d.jpg").unwrap(),
            "https://v11-weba.douyinvod.com/c/d.jpg"
        );
        assert_eq!(
            resolve_location("https://v11-weba.douyinvod.com/a/b.jpg", "d.jpg").unwrap(),
            "https://v11-weba.douyinvod.com/a/d.jpg"
        );
        // … and the resolved URL is what media_url then checks.
        let resolved =
            resolve_location("https://v11-weba.douyinvod.com/a/b.jpg", "//evil.com/x.jpg").unwrap();
        assert!(media_url(&resolved).is_err());
        let offsite =
            resolve_location("https://v11-weba.douyinvod.com/a/b.jpg", "http://x/").unwrap();
        assert!(media_url(&offsite).is_err());
        assert!(resolve_location("not-a-url", "/x").is_err());
    }

    #[cfg(windows)]
    #[test]
    fn downloaded_wide_cover_is_resized_before_publishing() {
        use crate::cover_optimize::{jpeg_dimensions, test_jpeg_bytes};
        let dir = scratch("resize-download");
        let wide = test_jpeg_bytes(1000, 600);
        let small = test_jpeg_bytes(400, 300);
        let wide_bytes = wide.clone();
        let small_bytes = small.clone();
        let fetch = move |url: &str| -> Result<Vec<u8>, CoverError> {
            if url.ends_with("/wide.jpg") {
                Ok(wide_bytes.clone())
            } else {
                Ok(small_bytes.clone())
            }
        };
        let rows = vec![
            row("6001", "https://v11-weba.douyinvod.com/wide.jpg"),
            row("6002", "https://v11-weba.douyinvod.com/small.jpg"),
        ];
        let failures = fetch_covers_with(&dir, "acc", &rows, 2, FAST, Some(&fetch));
        assert!(failures.is_empty(), "{failures:?}");
        let stored_wide = std::fs::read(dir.join("covers").join("6001.jpg")).unwrap();
        assert_eq!(jpeg_dimensions(&stored_wide), Some((360, 216)));
        let stored_small = std::fs::read(dir.join("covers").join("6002.jpg")).unwrap();
        assert_eq!(stored_small, small);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn real_download_path_rejects_untrusted_hosts_before_connecting() {
        let client = build_client().unwrap();
        let err = download_cover(&client, "https://evil.example.com/x.jpg").unwrap_err();
        assert_eq!(err.describe(), "ValueError untrusted media URL");
        let err = download_cover(&client, "file:///etc/passwd").unwrap_err();
        assert_eq!(err.describe(), "ValueError untrusted media URL");
    }
}
