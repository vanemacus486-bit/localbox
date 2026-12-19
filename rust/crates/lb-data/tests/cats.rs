//! `cats.rs` — built-in table, `load_categories`, `_cat_hits`, `build_categories`.
//! Expected values were produced by the Python implementation (`douyin_lib.py`).

mod util;

use lb_data::cats::{self, CatEntry, Rule};
use lb_data::rows::{self, Row};
use serde_json::{json, Value};
use std::collections::HashSet;
use util::{lib_entry, temp_dir, write};

fn rule_with(
    tags: &[&str],
    kw: &[&str],
    dance: &[&str],
    fit: &[&str],
    neg: &[&str],
    min: i64,
    label: &str,
) -> Rule {
    Rule {
        tags: tags.iter().map(|s| s.to_string()).collect(),
        kw: kw.iter().map(|s| s.to_string()).collect(),
        dance: dance.iter().map(|s| s.to_string()).collect(),
        fit: fit.iter().map(|s| s.to_string()).collect(),
        neg: neg.iter().map(|s| s.to_string()).collect(),
        w_tag: 3,
        w_kw: 0,
        w_dance: 2,
        w_fit: 1,
        min,
        author_score: 1,
        cap: 300,
        hint: String::new(),
        label: label.to_string(),
        why: None,
    }
}

fn entry(key: &str, label: &str, rule: Rule) -> CatEntry {
    CatEntry {
        key: key.to_string(),
        label: label.to_string(),
        rule,
    }
}

/// Build rows through the real loader so the key order matches the builder.
fn loaded(dir: &std::path::Path, name: &str, kind: &str, rows: Vec<Value>) -> Vec<Row> {
    let path = dir.join(name);
    write(&path, &serde_json::to_string(&Value::Array(rows)).unwrap());
    rows::load_rows(&path, kind)
}

fn lib_row(id: &str, seq: i64, desc: &str, author: &str, publish: &str, window: &str) -> Value {
    lib_entry(&[
        ("aweme_id", json!(id)),
        ("seq", json!(seq)),
        ("desc", json!(desc)),
        ("author", json!(author)),
        ("author_uid", json!("1")),
        ("publish", json!(publish)),
        ("digg", json!(1)),
        ("duration_ms", json!(15000)),
        ("url", json!(format!("https://www.douyin.com/video/{id}"))),
        ("cover", json!("")),
        ("collect_window", json!(window)),
        ("like_window", json!(window)),
    ])
}

// ---------------------------------------------------------------------------
// built-in table
// ---------------------------------------------------------------------------

#[test]
fn builtin_table_is_verbatim_from_douyin_lib() {
    assert_eq!(cats::builtin_cat_keys(), vec!["hot"]);
    let builtins = cats::builtin_cats();
    assert_eq!(builtins.len(), 1);
    let hot = &builtins[0];
    assert_eq!(hot.key, "hot");
    assert_eq!(hot.label, "分类");
    assert_eq!(hot.rule.label, "分类");
    assert_eq!(hot.rule.hint, "", "builtins carry the why text, not a hint");
    assert_eq!(
        hot.rule.why.as_deref(),
        Some("必须带妹子/颜值/身材信号（标签 3 分或文案 1 分）；再按 舞蹈 2 分 · 瑜伽/健身 1 分 加分，<3 分不收；带否定词的一律不要")
    );
    assert_eq!(hot.rule.tags.len(), 74);
    assert_eq!(hot.rule.kw.len(), 37);
    assert_eq!(hot.rule.dance.len(), 27);
    assert_eq!(hot.rule.fit.len(), 16);
    assert_eq!(hot.rule.neg.len(), 82);
    assert_eq!(
        (
            hot.rule.w_tag,
            hot.rule.w_kw,
            hot.rule.w_dance,
            hot.rule.w_fit,
            hot.rule.min
        ),
        (3, 0, 2, 1, 3)
    );
    assert_eq!((hot.rule.author_score, hot.rule.cap), (1, 300));
    // the two duplicated tags are part of the table (they score twice)
    assert_eq!(hot.rule.tags.iter().filter(|t| *t == "长腿").count(), 2);
    assert_eq!(hot.rule.tags.iter().filter(|t| *t == "美腿").count(), 2);
    assert_eq!(hot.rule.tags[0], "甜妹");
    assert_eq!(hot.rule.tags[73], "美腿");
    assert_eq!(hot.rule.kw[36], "律动");
    assert_eq!(hot.rule.dance[0], "舞蹈");
    assert_eq!(hot.rule.fit[0], "瑜伽");
    assert_eq!(hot.rule.neg[0], "儿子");
    assert_eq!(hot.rule.neg[81], "拉丁");
}

// ---------------------------------------------------------------------------
// load_categories
// ---------------------------------------------------------------------------

#[test]
fn load_categories_without_a_file_returns_the_builtins() {
    let dir = temp_dir("cats-nofile");
    let got = cats::load_categories(&dir.join("categories.json"));
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].key, "hot");
    assert_eq!(got[0].rule.tags.len(), 74);
}

#[test]
fn load_categories_merges_overrides_and_appends() {
    let dir = temp_dir("cats-merge");
    let path = dir.join("categories.json");
    let file = json!({
        "categories": [
            // overrides "hot": missing fields fall back to defaults, NOT to the built-in lists
            {"id": "hot", "label": "自定义", "hint": "h", "tags": ["甜妹"], "cap": 250},
            // new id appended at the end
            {"id": "dance_only", "label": "只看跳舞", "dance": ["卡点舞"], "min": 2},
            // skipped: leading underscore / empty / missing / not a dict
            {"id": "_internal", "label": "x"},
            {"id": "  ", "label": "blank"},
            {"label": "no id"},
            "junk",
            // a duplicate id keeps the first position and the last content
            {"id": "dance_only", "label": "只看跳舞2"}
        ]
    });
    write(&path, &serde_json::to_string(&file).unwrap());

    let got = cats::load_categories(&path);
    let keys: Vec<&str> = got.iter().map(|c| c.key.as_str()).collect();
    assert_eq!(keys, vec!["hot", "dance_only"]);

    let hot = &got[0];
    assert_eq!(hot.label, "自定义");
    assert_eq!(hot.rule.label, "自定义");
    assert_eq!(hot.rule.hint, "h");
    assert_eq!(hot.rule.why, None, "a user rule has no why text");
    assert_eq!(hot.rule.tags, vec!["甜妹".to_string()]);
    assert!(hot.rule.kw.is_empty());
    assert!(hot.rule.dance.is_empty());
    assert!(hot.rule.neg.is_empty());
    assert_eq!(
        (
            hot.rule.w_tag,
            hot.rule.w_kw,
            hot.rule.w_dance,
            hot.rule.w_fit
        ),
        (3, 0, 2, 1),
        "defaults for the fields the file omits"
    );
    assert_eq!(
        (hot.rule.min, hot.rule.author_score, hot.rule.cap),
        (3, 1, 250)
    );

    let dance = &got[1];
    assert_eq!(dance.label, "只看跳舞2");
    // Python: the later duplicate id replaces the whole entry, missing fields fall back to defaults.
    assert_eq!(dance.rule.dance, Vec::<String>::new());
    assert_eq!(dance.rule.min, 3);
    assert_eq!(dance.rule.cap, 300, "cap defaults to 300");
    assert_eq!(dance.rule.label, "只看跳舞2");
}

#[test]
fn load_categories_coerces_types_like_python() {
    let dir = temp_dir("cats-coerce");
    let path = dir.join("categories.json");
    let file = json!({
        "categories": [
            {"id": "coerced", "label": "强制", "tags": "ab", "kw": [1, true, null],
             "w_tag": "4", "w_kw": 1.9, "min": true, "author_score": null, "cap": "120",
             "hint": null}
        ]
    });
    write(&path, &serde_json::to_string(&file).unwrap());
    let got = cats::load_categories(&path);
    let r = &got[1].rule;
    assert_eq!(
        r.tags,
        vec!["a".to_string(), "b".to_string()],
        "a string iterates as chars"
    );
    assert_eq!(
        r.kw,
        vec!["1".to_string(), "True".to_string(), "None".to_string()]
    );
    assert_eq!(
        (r.w_tag, r.w_kw, r.min, r.author_score, r.cap),
        (4, 1, 1, 1, 120)
    );
    assert_eq!(r.hint, "");
    // label missing -> the id is used
    let dir2 = temp_dir("cats-label");
    let path2 = dir2.join("categories.json");
    write(
        &path2,
        &serde_json::to_string(&json!({"categories": [{"id": "noid"}]})).unwrap(),
    );
    assert_eq!(cats::load_categories(&path2)[1].label, "noid");
}

#[test]
fn load_categories_survives_a_broken_file() {
    let dir = temp_dir("cats-broken");
    let path = dir.join("categories.json");
    write(&path, "{oops");
    assert_eq!(cats::load_categories(&path).len(), 1);
    write(&path, "[1,2,3]");
    assert_eq!(cats::load_categories(&path).len(), 1);
}

// ---------------------------------------------------------------------------
// cat_hits
// ---------------------------------------------------------------------------

#[test]
fn cat_hits_scores_sorts_and_marks_rows() {
    let dir = temp_dir("cat-hits");
    let rows = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            lib_row(
                "1",
                -1,
                "甜妹日常 #甜妹",
                "小雅",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "2",
                -2,
                "普通记录",
                "路人",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "3",
                -3,
                "瑜伽 #瑜伽",
                "瑜伽小姐姐",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "4",
                -4,
                "舞蹈 #舞蹈 美女",
                "阿舞",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "5",
                -5,
                "黑丝 长腿 美女",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "6",
                -6,
                "跳舞的女孩 舞蹈 卡点舞 小姐姐",
                "舞者小美",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "7",
                -7,
                "带娃 #甜妹 #亲子",
                "宝妈",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );
    let hot = cats::builtin_cats().remove(0);
    let picked = cats::cat_hits(&rows, &hot.rule);

    // verified against douyin_lib._cat_hits on the same input
    let got: Vec<(&str, Vec<&str>, &str)> = picked
        .iter()
        .map(|r| {
            (
                r["aweme_id"].as_str().unwrap(),
                r["hit"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_str().unwrap())
                    .collect(),
                r["cat"].as_str().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        got,
        vec![
            (
                "6",
                vec!["小姐姐", "女孩", "跳舞的女孩", "舞蹈", "跳舞"],
                "分类"
            ),
            ("5", vec!["美女", "长腿", "黑丝", "长腿"], "分类"),
            ("4", vec!["美女", "舞蹈", "舞"], "分类"),
            ("1", vec!["甜妹"], "分类"),
        ]
    );
    // inputs are not touched by the clone-based version
    assert!(rows[0].get("hit").is_none());
    assert!(rows[0].get("cat").is_none());
    // row 3 (瑜伽 only) and row 2 (nothing) never make it; row 7 is negated
    assert!(!picked.iter().any(|r| r["aweme_id"] == json!("3")));
    assert!(!picked.iter().any(|r| r["aweme_id"] == json!("2")));
    assert!(!picked.iter().any(|r| r["aweme_id"] == json!("7")));
}

#[test]
fn cat_hits_requires_a_girl_signal_and_honours_weights() {
    let dir = temp_dir("cat-hits-girl");
    let rows = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            // dance only: no tag/kw signal -> girl stays False -> dropped
            lib_row(
                "1",
                -1,
                "舞蹈 打卡",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // kw-only signal (worth 0 points) + dance -> 2 points, below min 3
            lib_row(
                "2",
                -2,
                "气质 舞蹈",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // tag 甜妹 (3) is enough on its own
            lib_row(
                "3",
                -3,
                "甜妹",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // author name only adds 1 point, never enough alone
            lib_row(
                "4",
                -4,
                "什么都没有",
                "爱跳舞的女孩",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            // "舞" is in both dance and the negation-free side
            lib_row(
                "5",
                -5,
                "美女 舞",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );
    let hot = cats::builtin_cats().remove(0);
    let picked = cats::cat_hits(&rows, &hot.rule);
    let ids: Vec<&str> = picked
        .iter()
        .map(|r| r["aweme_id"].as_str().unwrap())
        .collect();
    // Python ground truth: row 2 = 气质 (kw sets girl) + 舞蹈 & 舞 (4) -> 4; row 5 = 美女 (3) + 舞 (2) -> 5.
    assert_eq!(ids, vec!["2", "5", "3"]);
    assert_eq!(picked[0]["hit"], json!(["气质", "舞蹈", "舞"]));

    // a rule whose min is 1 accepts the kw-only row and gives the author bonus
    let loose = rule_with(&[], &["气质"], &["舞蹈"], &[], &[], 1, "松");
    let picked = cats::cat_hits(&rows, &loose);
    // row 2: kw 气质 (0, sets girl) + dance 舞蹈 (2) = 2 >= 1; others lack a girl signal.
    assert_eq!(picked.len(), 1);
    let ids: Vec<&str> = picked
        .iter()
        .map(|r| r["aweme_id"].as_str().unwrap())
        .collect();
    assert_eq!(ids, vec!["2"]);
    assert_eq!(picked[0]["cat"], json!("松"));
}

#[test]
fn cat_hits_keeps_at_most_five_hits() {
    let dir = temp_dir("cat-hits-cap");
    let rows = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![lib_row(
            "1",
            -1,
            "甜妹 美女 小姐姐 颜值 身材 好身材 辣妹",
            "x",
            "2026-07-05 10:00",
            "2026-07-01 ~ 2026-07-10",
        )],
    );
    let hot = cats::builtin_cats().remove(0);
    let picked = cats::cat_hits(&rows, &hot.rule);
    assert_eq!(
        picked[0]["hit"],
        json!(["甜妹", "美女", "小姐姐", "颜值", "身材"])
    );
}

// ---------------------------------------------------------------------------
// build_categories
// ---------------------------------------------------------------------------

#[test]
fn build_categories_shares_one_row_object_between_categories() {
    let dir = temp_dir("build-cats");
    let fav = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            lib_row(
                "1",
                -1,
                "甜妹 #舞蹈",
                "小雅",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "2",
                -2,
                "什么都没有",
                "路人",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "3",
                -3,
                "甜妹 舞蹈",
                "小雅",
                "2026-02-05 10:00",
                "2026-01-01 ~ 2026-01-10",
            ),
        ],
    );
    let like = loaded(
        &dir,
        "likes.json",
        "like",
        vec![
            // same id as favorites -> sources collect both
            lib_row(
                "1",
                -1,
                "甜妹 #舞蹈",
                "小雅",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "4",
                -4,
                "舞蹈 舞蹈",
                "x",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );

    let alpha = entry(
        "alpha",
        "甲",
        rule_with(&["甜妹"], &[], &[], &[], &[], 3, "甲"),
    );
    let beta = entry(
        "beta",
        "乙",
        rule_with(&["舞蹈"], &[], &[], &[], &[], 3, "乙"),
    );
    let cats = vec![alpha, beta];

    let bins = cats::build_categories(&fav, &like, &cats, &|_key| HashSet::new());
    let keys: Vec<&str> = bins.keys().map(|s| s.as_str()).collect();
    assert_eq!(keys, vec!["alpha", "beta"]);

    let alpha_ids: Vec<String> = bins["alpha"]
        .iter()
        .map(|s| s.borrow()["aweme_id"].as_str().unwrap().to_string())
        .collect();
    let beta_ids: Vec<String> = bins["beta"]
        .iter()
        .map(|s| s.borrow()["aweme_id"].as_str().unwrap().to_string())
        .collect();
    // seq is negative and sorted ascending: -3 before -1; beta matches the like row too.
    assert_eq!(alpha_ids, vec!["3", "1"]);
    assert_eq!(beta_ids, vec!["4", "3", "1"]);

    // rows 1 and 3 are shared between the two categories (same Rc)
    // alpha[0] is row 3, which is beta[1]; the same Rc is shared.
    assert!(std::rc::Rc::ptr_eq(&bins["alpha"][0], &bins["beta"][1]));

    // the LAST category that picked a row owns its `cat` / `hit` values
    let shared = bins["alpha"][0].borrow().clone();
    assert_eq!(shared["cat"], json!("乙"));
    assert_eq!(shared["hit"], json!(["舞蹈"]));
    // row 3 exists only in favorites; its publish month is 2026-02.
    assert_eq!(shared["sources"], json!("收藏"));
    assert_eq!(shared["srcs"], json!(["收藏"]));
    assert_eq!(shared["time_window"], json!("2026-02-01 ~ 2026-02-31"));
    assert_eq!(bins["beta"][0].borrow()["cat"], json!("乙"));

    // key order: original row keys, then time_window, srcs, hit, cat, sources
    let keys: Vec<&str> = shared.keys().map(|s| s.as_str()).collect();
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
            "q",
            "time_window",
            "srcs",
            "hit",
            "cat",
            "sources"
        ]
    );

    // a 7-char publish ("2026-07") still yields a full month window (Python len>=7)
    let dir2 = temp_dir("build-cats-window");
    let fav2 = loaded(
        &dir2,
        "favorites.json",
        "fav",
        vec![lib_row(
            "9",
            -1,
            "甜妹",
            "a",
            "2026-07",
            "2026-07-01 ~ 2026-07-10",
        )],
    );
    let only = vec![entry(
        "alpha",
        "甲",
        rule_with(&["甜妹"], &[], &[], &[], &[], 3, "甲"),
    )];
    let bins2 = cats::build_categories(&fav2, &[], &only, &|_| HashSet::new());
    assert_eq!(
        bins2["alpha"][0].borrow()["time_window"],
        json!("2026-07-01 ~ 2026-07-31")
    );
}

#[test]
fn build_categories_drops_excluded_ids_per_category() {
    let dir = temp_dir("build-cats-exclude");
    let fav = loaded(
        &dir,
        "favorites.json",
        "fav",
        vec![
            lib_row(
                "1",
                -1,
                "甜妹",
                "a",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
            lib_row(
                "2",
                -2,
                "甜妹",
                "b",
                "2026-07-05 10:00",
                "2026-07-01 ~ 2026-07-10",
            ),
        ],
    );
    let cats1 = vec![
        entry(
            "alpha",
            "甲",
            rule_with(&["甜妹"], &[], &[], &[], &[], 3, "甲"),
        ),
        entry(
            "beta",
            "乙",
            rule_with(&["甜妹"], &[], &[], &[], &[], 3, "乙"),
        ),
    ];
    // only "alpha" has a removal ledger
    let excluded = |key: &str| -> HashSet<String> {
        if key == "alpha" {
            ["1".to_string()].into_iter().collect()
        } else {
            HashSet::new()
        }
    };
    let bins = cats::build_categories(&fav, &[], &cats1, &excluded);
    let ids = |v: &Vec<cats::SharedRow>| -> Vec<String> {
        v.iter()
            .map(|s| s.borrow()["aweme_id"].as_str().unwrap().to_string())
            .collect()
    };
    assert_eq!(ids(&bins["alpha"]), vec!["2"]);
    assert_eq!(ids(&bins["beta"]), vec!["2", "1"]);
}

#[test]
fn build_categories_of_an_empty_library_is_empty() {
    let dir = temp_dir("build-cats-empty");
    let hot = cats::builtin_cats();
    let bins = cats::build_categories(&[], &[], &hot, &|_| HashSet::new());
    assert_eq!(bins.len(), 1);
    assert!(bins["hot"].is_empty());
    let _ = dir;
}
