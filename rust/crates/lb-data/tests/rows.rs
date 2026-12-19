//! `rows.rs` — quarter_of / split_even / media_fields / load_rows / assign_batches.
//! Expected values were produced by the Python implementation (`douyin_lib.py`).

mod util;

use lb_data::rows::{self, Row};
use serde_json::{json, Value};
use util::{lib_entry, temp_dir, write};

fn row(pairs: &[(&str, Value)]) -> Row {
    pairs
        .iter()
        .map(|(k, v)| (k.to_string(), v.clone()))
        .collect()
}

// ---------------------------------------------------------------------------
// quarter_of
// ---------------------------------------------------------------------------

#[test]
fn quarter_of_reads_the_window_prefix() {
    assert_eq!(
        rows::quarter_of("2026-07-01 ~ 2026-07-10").as_deref(),
        Some("2026Q3")
    );
    assert_eq!(
        rows::quarter_of("2026-01-01 ~ 2026-01-10").as_deref(),
        Some("2026Q1")
    );
    assert_eq!(
        rows::quarter_of("2026-12-31 ~ 2026-12-31").as_deref(),
        Some("2026Q4")
    );
    assert_eq!(rows::quarter_of("2026-13-01").as_deref(), Some("2026Q5"));
    // Python: (0 - 1) // 3 + 1 == 0 -> "2026Q0"
    assert_eq!(rows::quarter_of("2026-00-01").as_deref(), Some("2026Q0"));
    assert_eq!(rows::quarter_of(""), None);
    assert_eq!(rows::quarter_of("时间未知"), None);
    assert_eq!(rows::quarter_of("2026-1-01"), None);
    assert_eq!(rows::quarter_of("2026/07/01"), None);
    assert_eq!(rows::quarter_of("abcd-07-01"), None);
    assert_eq!(rows::quarter_of("2026-07").as_deref(), Some("2026Q3"));
}

// ---------------------------------------------------------------------------
// split_even
// ---------------------------------------------------------------------------

#[test]
fn split_even_matches_python() {
    assert_eq!(rows::split_even(0, 80, 4), vec![0]);
    assert_eq!(rows::split_even(5, 10, 4), vec![5]);
    assert_eq!(rows::split_even(1, 2, 4), vec![1]);
    assert_eq!(rows::split_even(3, 2, 4), vec![2, 1]);
    assert_eq!(rows::split_even(11, 10, 4), vec![6, 5]);
    assert_eq!(rows::split_even(83, 80, 4), vec![42, 41]);
    assert_eq!(rows::split_even(100, 10, 4), vec![25, 25, 25, 25]);
    // MAX_PARTS caps the slice count: 400 / cap 80 would be 5 slices.
    assert_eq!(rows::split_even(400, 80, 4), vec![100, 100, 100, 100]);
}

// ---------------------------------------------------------------------------
// media_fields
// ---------------------------------------------------------------------------

#[test]
fn media_fields_keeps_milliseconds_and_never_invents_short_video() {
    // plain video: keep the exact value, seconds only for display
    assert_eq!(
        rows::media_fields(&row(&[("duration_ms", json!(12345.6))])),
        (json!(12345.6), "unknown".to_string(), 12)
    );
    assert_eq!(
        rows::media_fields(&row(&[
            ("duration_ms", json!(31500)),
            ("kind", json!("video"))
        ])),
        (json!(31500), "video".to_string(), 31)
    );
    // boolean / string / zero / negative durations are not durations
    for bad in [
        json!(true),
        json!("12345"),
        json!(0),
        json!(-5),
        Value::Null,
    ] {
        assert_eq!(
            rows::media_fields(&row(&[("duration_ms", bad.clone())])),
            (Value::Null, "unknown".to_string(), 0),
            "duration_ms = {bad}"
        );
    }
    // missing key
    assert_eq!(
        rows::media_fields(&row(&[])),
        (Value::Null, "unknown".to_string(), 0)
    );

    // explicit non-video signals -> media_kind "image", dur forced to 0
    let cases: Vec<Vec<(&str, Value)>> = vec![
        vec![("aweme_type", json!(68)), ("duration_ms", json!(5000))],
        vec![
            ("images", json!([{"url": "x"}])),
            ("duration_ms", json!(5000)),
        ],
        vec![
            ("image_post_info", json!({"images": [1]})),
            ("duration_ms", json!(5000)),
        ],
        vec![("is_live", json!(true)), ("duration_ms", json!(5000))],
        vec![("is_live_photo", json!(true)), ("duration_ms", json!(5000))],
        vec![("is_image", json!(true)), ("duration_ms", json!(5000))],
        vec![("media_kind", json!("album"))],
        vec![("media_type", json!("PHOTO"))],
        vec![("kind", json!("图文"))],
    ];
    for pairs in cases {
        let expect_ms = if pairs.iter().any(|(k, _)| *k == "duration_ms") {
            json!(5000)
        } else {
            Value::Null
        };
        // Python: next((k for k in kinds if k in non_video), "image") — the first
        // explicit non-video kind wins, otherwise the fallback label is "image".
        let non_video = ["image", "album", "live", "photo", "图文", "图集", "实况"];
        let kinds = ["media_kind", "kind", "media_type"]
            .iter()
            .map(|k| {
                pairs
                    .iter()
                    .find(|(pk, _)| pk == k)
                    .map(|(_, v)| v.as_str().unwrap_or("").to_lowercase())
                    .unwrap_or_default()
            })
            .collect::<Vec<_>>();
        let expect_kind = kinds
            .iter()
            .find(|k| non_video.contains(&k.as_str()))
            .cloned()
            .unwrap_or_else(|| "image".to_string());
        let (ms, kind, dur) = rows::media_fields(&row(&pairs));
        assert_eq!(kind, expect_kind, "{pairs:?}");
        assert_eq!(dur, 0, "{pairs:?}");
        assert_eq!(ms, expect_ms, "{pairs:?}");
    }

    // the first listed non-video kind wins the label
    assert_eq!(
        rows::media_fields(&row(&[
            ("media_kind", json!("图文")),
            ("kind", json!("video"))
        ]))
        .1,
        "图文"
    );
    // empty images list is not a signal
    assert_eq!(
        rows::media_fields(&row(&[("images", json!([])), ("kind", json!("video"))])).1,
        "video"
    );
    // aweme_type as a string still counts
    assert_eq!(
        rows::media_fields(&row(&[("aweme_type", json!("68"))])).1,
        "image"
    );
    // ... but not the float 68.0 (Python str(68.0) == "68.0")
    assert_eq!(
        rows::media_fields(&row(&[("aweme_type", json!(68.0))])).1,
        "unknown"
    );
}

// ---------------------------------------------------------------------------
// load_rows
// ---------------------------------------------------------------------------

#[test]
fn load_rows_normalizes_fields_and_keeps_key_order() {
    let dir = temp_dir("load-rows");
    let path = dir.join("favorites.json");
    let raw = vec![
        lib_entry(&[
            ("aweme_id", json!("1")),
            ("seq", json!(-5)),
            ("desc", json!("x".repeat(200))),
            ("author", json!("作者")),
            ("author_uid", json!(12345)),
            ("publish", json!("2026-07-05 10:00:00.000")),
            ("digg", json!(7)),
            ("duration_ms", json!(15000)),
            ("collect_window", json!("2026-07-01 ~ 2026-07-10")),
        ]),
        lib_entry(&[
            ("aweme_id", json!("2")),
            ("collect_window", json!("2026-01-01 ~ 2026-01-10")),
        ]),
        lib_entry(&[("desc", json!("no id"))]),
        lib_entry(&[
            ("aweme_id", json!("3")),
            ("seq", json!(1.5)),
            ("collect_window", json!("bad")),
        ]),
    ];
    write(&path, &serde_json::to_string(&Value::Array(raw)).unwrap());

    let got = rows::load_rows(&path, "fav");
    assert_eq!(got.len(), 3, "rows without an aweme_id are dropped");

    let first = &got[0];
    let keys: Vec<&str> = first.keys().map(|s| s.as_str()).collect();
    assert_eq!(
        keys,
        vec![
            "aweme_id",
            "seq",
            "desc",
            "author",
            "author_uid",
            "publish",
            "digg",
            "duration_ms",
            "media_kind",
            "dur",
            "url",
            "cover",
            "window",
            "q"
        ]
    );
    assert_eq!(
        first["desc"],
        json!("x".repeat(160)),
        "desc is truncated to 160 chars"
    );
    assert_eq!(
        first["publish"],
        json!("2026-07-05 10:00"),
        "publish is truncated to 16 chars"
    );
    assert_eq!(first["author_uid"], json!("12345"));
    assert_eq!(first["digg"], json!(7));
    assert_eq!(first["dur"], json!(15));
    assert_eq!(
        first["url"],
        json!("https://www.douyin.com/video/1"),
        "default url"
    );
    assert_eq!(first["cover"], json!(""), "missing cover -> empty string");
    assert_eq!(first["q"], json!("2026Q3"));

    // missing keys -> JSON null for digg, defaults elsewhere; seq falls back to the index
    let second = &got[1];
    assert_eq!(second["seq"], json!(1), "index of the raw list (row 1)");
    assert_eq!(second["digg"], Value::Null);
    assert_eq!(second["desc"], json!(""));
    assert_eq!(second["author"], json!(""));
    assert_eq!(second["duration_ms"], Value::Null);
    assert_eq!(second["media_kind"], json!("unknown"));
    assert_eq!(second["dur"], json!(0));
    assert_eq!(second["q"], json!("2026Q1"));

    // non-int seq falls back to the index (row 3 of the raw list)
    let third = &got[2];
    assert_eq!(third["seq"], json!(3));
    assert_eq!(third["window"], json!("bad"));
    assert_eq!(third["q"], json!("时间未知"));

    // rows are sorted by seq (stable): 1 (row 1), 2 (row 2), 3 (row 3)
    assert_eq!(got[1]["aweme_id"], json!("2"));
    assert_eq!(got[2]["aweme_id"], json!("3"));

    // missing file / malformed file -> empty, never a panic
    assert!(rows::load_rows(&dir.join("nope.json"), "fav").is_empty());
    write(&dir.join("broken.json"), "{not json");
    assert!(rows::load_rows(&dir.join("broken.json"), "fav").is_empty());
    write(&dir.join("object.json"), "{\"a\": 1}");
    assert!(rows::load_rows(&dir.join("object.json"), "like").is_empty());
}

#[test]
fn load_rows_uses_the_window_key_for_the_kind() {
    let dir = temp_dir("load-rows-kind");
    let path = dir.join("likes.json");
    let raw = vec![lib_entry(&[
        ("aweme_id", json!("1")),
        ("collect_window", json!("2026-07-01 ~ 2026-07-10")),
        ("like_window", json!("2026-04-01 ~ 2026-04-10")),
    ])];
    write(&path, &serde_json::to_string(&Value::Array(raw)).unwrap());
    let fav = rows::load_rows(&path, "fav");
    let like = rows::load_rows(&path, "like");
    assert_eq!(fav[0]["window"], json!("2026-07-01 ~ 2026-07-10"));
    assert_eq!(like[0]["window"], json!("2026-04-01 ~ 2026-04-10"));
    assert_eq!(like[0]["q"], json!("2026Q2"));
}

// ---------------------------------------------------------------------------
// assign_batches
// ---------------------------------------------------------------------------

fn batching_fixture() -> Vec<Row> {
    let mk = |id: &str, seq: i64, win: &str| {
        let mut r: Row = Row::new();
        r.insert("aweme_id".to_string(), json!(id));
        r.insert("seq".to_string(), json!(seq));
        r.insert("desc".to_string(), json!("d"));
        r.insert("author".to_string(), json!("a"));
        r.insert("author_uid".to_string(), json!("1"));
        r.insert("publish".to_string(), json!("2026-07-05 10:00"));
        r.insert("digg".to_string(), json!(1));
        r.insert("duration_ms".to_string(), json!(1000));
        r.insert("media_kind".to_string(), json!("unknown"));
        r.insert("dur".to_string(), json!(1));
        r.insert("url".to_string(), json!("u"));
        r.insert("cover".to_string(), json!("c"));
        r.insert("window".to_string(), json!(win));
        r.insert("q".to_string(), json!("2026Q3"));
        r
    };
    vec![
        mk("1", 1, "2026-07-01 ~ 2026-07-10"),
        mk("2", 2, "2026-07-01 ~ 2026-07-10"),
        mk("3", 3, "2026-07-01 ~ 2026-07-10"),
        mk("4", 4, "2026-01-01 ~ 2026-01-10"),
        mk("5", 5, "2026-01-01 ~ 2026-01-10"),
        mk("6", 6, ""),
    ]
}

#[test]
fn assign_batches_orders_newest_first_and_appends_batch() {
    let mut rs = batching_fixture();
    let batches = rows::assign_batches(&mut rs, 2);

    let got: Vec<(String, String, usize, usize, usize, Vec<String>)> = batches
        .iter()
        .map(|b| {
            (
                b.name.clone(),
                b.q.clone(),
                b.part,
                b.parts,
                b.count,
                b.ids.clone(),
            )
        })
        .collect();
    assert_eq!(
        got,
        vec![
            (
                "时间未知".to_string(),
                "时间未知".to_string(),
                1,
                1,
                1,
                vec!["6".to_string()]
            ),
            (
                "2026Q3 · 1/2".to_string(),
                "2026Q3".to_string(),
                1,
                2,
                2,
                vec!["1".to_string(), "2".to_string()]
            ),
            (
                "2026Q3 · 2/2".to_string(),
                "2026Q3".to_string(),
                2,
                2,
                1,
                vec!["3".to_string()]
            ),
            (
                "2026Q1".to_string(),
                "2026Q1".to_string(),
                1,
                1,
                2,
                vec!["4".to_string(), "5".to_string()]
            ),
        ]
    );

    // rows are reordered in place: quarter ascending, then seq; unknown last
    assert_eq!(
        rs.iter()
            .map(|r| r["aweme_id"].as_str().unwrap())
            .collect::<Vec<_>>(),
        vec!["4", "5", "1", "2", "3", "6"]
    );
    // "q" keeps its slot, "batch" is appended at the end
    let keys: Vec<&str> = rs[0].keys().map(|s| s.as_str()).collect();
    assert_eq!(keys.last(), Some(&"batch"));
    assert_eq!(keys[keys.len() - 2], "q");
    assert_eq!(rs[0]["q"], json!("2026Q1"));
    assert_eq!(rs[0]["batch"], json!("2026Q1"));
    assert_eq!(rs[5]["q"], Value::Null, "no window -> null q");
    assert_eq!(rs[5]["batch"], json!("时间未知"));

    // BatchMeta serializes with the fixed key order the page expects
    let meta = batches[1].to_json();
    let keys: Vec<&str> = meta
        .as_object()
        .unwrap()
        .keys()
        .map(|s| s.as_str())
        .collect();
    assert_eq!(keys, vec!["name", "q", "part", "parts", "count", "ids"]);
    assert_eq!(meta["part"], json!(1));
    assert_eq!(meta["ids"], json!(["1", "2"]));
}

#[test]
fn assign_batches_sets_q_when_the_row_had_none() {
    let mut rs = vec![row(&[
        ("aweme_id", json!("1")),
        ("seq", json!(1)),
        ("window", json!("2026-10-01 ~ 2026-10-10")),
    ])];
    let batches = rows::assign_batches(&mut rs, 80);
    assert_eq!(batches.len(), 1);
    assert_eq!(batches[0].name, "2026Q4");
    assert_eq!(rs[0]["q"], json!("2026Q4"));
    assert_eq!(rs[0]["batch"], json!("2026Q4"));
    let keys: Vec<&str> = rs[0].keys().map(|s| s.as_str()).collect();
    assert_eq!(keys, vec!["aweme_id", "seq", "window", "q", "batch"]);
}

#[test]
fn assign_batches_caps_parts_at_four() {
    let mut rs: Vec<Row> = (0..400)
        .map(|i| {
            row(&[
                ("aweme_id", json!(format!("{i}"))),
                ("seq", json!(i)),
                ("window", json!("2026-07-01 ~ 2026-07-10")),
            ])
        })
        .collect();
    let batches = rows::assign_batches(&mut rs, 80);
    assert_eq!(batches.len(), 4);
    assert!(batches.iter().all(|b| b.parts == 4 && b.count == 100));
    assert_eq!(batches[0].name, "2026Q3 · 1/4");
    assert_eq!(batches[3].name, "2026Q3 · 4/4");
    assert_eq!(batches[0].ids[0], "0");
    assert_eq!(batches[3].ids[99], "399");
}

#[test]
fn assign_batches_of_an_empty_list_is_empty() {
    let mut rs: Vec<Row> = Vec::new();
    assert!(rows::assign_batches(&mut rs, 80).is_empty());
}
