//! Category rules + scoring (port of `douyin_lib.py` CATEGORIES /
//! `load_categories` / `_cat_hits` / `build_categories`).
//!
//! Shared-object semantics matter: in Python every category picks from the same
//! row dict objects, so `hit` / `cat` on a row shared by two categories end up
//! holding the last category's values. Rows are therefore shared via `Rc<RefCell>`.

use crate::rows::{int_of, py_str, py_str_or_empty, truthy, Row};
use indexmap::IndexMap;
use serde_json::{Map, Value};
use std::cell::RefCell;
use std::collections::HashSet;
use std::path::Path;
use std::rc::Rc;

pub type SharedRow = Rc<RefCell<Row>>;

#[derive(Clone, Debug)]
pub struct Rule {
    pub tags: Vec<String>,
    pub kw: Vec<String>,
    pub dance: Vec<String>,
    pub fit: Vec<String>,
    pub neg: Vec<String>,
    pub w_tag: i64,
    pub w_kw: i64,
    pub w_dance: i64,
    pub w_fit: i64,
    pub min: i64,
    pub author_score: i64,
    pub cap: i64,
    pub hint: String,
    pub label: String,
    /// Built-in rule's `why` text (kept for `state()` hint fallback).
    pub why: Option<String>,
}

impl Default for Rule {
    fn default() -> Self {
        Rule {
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
            hint: String::new(),
            label: String::new(),
            why: None,
        }
    }
}

#[derive(Clone, Debug)]
pub struct CatEntry {
    pub key: String,
    pub label: String,
    pub rule: Rule,
}

/// Built-in category keys in order (`["hot"]`).
pub fn builtin_cat_keys() -> Vec<&'static str> {
    vec!["hot"]
}

/// Built-in default categories (the `CATEGORIES` table in `douyin_lib.py`).
///
/// The word lists are copied verbatim — including the two duplicated entries
/// (`长腿` / `美腿` in `tags`), which make a hit score twice in `_cat_hits`.
pub fn builtin_cats() -> Vec<CatEntry> {
    const HOT_TAGS: &[&str] = &[
        "甜妹",
        "美女",
        "小姐姐",
        "颜值",
        "身材",
        "好身材",
        "美女日常",
        "美少女",
        "氛围感美女",
        "辣妹",
        "纯欲",
        "又纯又欲",
        "性感",
        "撩人",
        "美腿",
        "长腿",
        "大长腿",
        "露腿",
        "腿控",
        "真空",
        "吊带",
        "紧身",
        "抹胸",
        "热裤",
        "短裙",
        "瑜伽裤",
        "包臀",
        "黑丝",
        "丝袜",
        "情头",
        "回头率",
        "五官",
        "素颜",
        "侧颜",
        "锁骨",
        "好身材养成",
        "出片",
        "氛围美女",
        "动感",
        "气质",
        "甜酷",
        "微胖",
        "热舞",
        "辣妹穿搭",
        "泳装",
        "比基尼",
        "露背",
        "露脐",
        "腰精",
        "小腰精",
        "腰臀比",
        "马甲线",
        "蜜桃臀",
        "翘臀",
        "腰线",
        "宽肩",
        "直角肩",
        "裙子",
        "裙装",
        "ootd",
        "穿搭",
        "换装",
        "试穿",
        "女大",
        "女生",
        "女孩",
        "御姐",
        "学姐",
        "闺蜜",
        "老婆",
        "女神",
        "凹凸",
        "长腿",
        "美腿",
    ];
    const HOT_KW: &[&str] = &[
        "擦边",
        "纯欲",
        "性感",
        "辣妹",
        "甜妹",
        "美女",
        "小姐姐",
        "颜值",
        "身材",
        "好身材",
        "露腿",
        "大长腿",
        "长腿",
        "美腿",
        "黑丝",
        "丝袜",
        "吊带",
        "紧身",
        "抹胸",
        "比基尼",
        "泳装",
        "瑜伽裤",
        "包臀",
        "短裙",
        "热裤",
        "真空",
        "锁骨",
        "回头率",
        "撩人",
        "氛围感",
        "试穿",
        "气质",
        "白月光",
        "老婆",
        "好看",
        "跳舞的女孩",
        "律动",
    ];
    const HOT_DANCE: &[&str] = &[
        "舞蹈",
        "跳舞",
        "手势舞",
        "卡点舞",
        "扭一扭",
        "慢摇",
        "浅跳一下",
        "舞",
        "编舞",
        "爵士",
        "韩舞",
        "女团舞",
        "宅舞",
        "翻跳",
        "变装舞",
        "蹦迪",
        "disco",
        "dance",
        "twerk",
        "kpop",
        "抖音潮流舞蹈地图",
        "一学就会系列",
        "卡点",
        "摇",
        "律动",
        "辣舞",
        "热舞",
    ];
    const HOT_FIT: &[&str] = &[
        "瑜伽",
        "普拉提",
        "pilates",
        "yoga",
        "拉伸",
        "身材管理",
        "体态",
        "塑形",
        "瘦身",
        "体态矫正",
        "开肩",
        "比基尼身材",
        "舞蹈生",
        "练舞",
        "练腰",
        "练臀",
    ];
    const HOT_NEG: &[&str] = &[
        "儿子",
        "女儿",
        "宝宝",
        "萌娃",
        "生女儿",
        "骗你生",
        "孕期",
        "宝妈",
        "亲子",
        "带娃",
        "小学",
        "初中",
        "高中生",
        "儿童",
        "早教",
        "幼儿园",
        "萌宠",
        "猫",
        "狗",
        "足球",
        "篮球",
        "中长跑",
        "马拉松",
        "田径",
        "体育生",
        "拳击",
        "跑酷",
        "滑板",
        "健身器材",
        "游戏",
        "我的世界",
        "steam",
        "荒野大镖客",
        "单机",
        "解说",
        "教程",
        "干货",
        "科普",
        "编程",
        "人工智能",
        "程序员",
        "高考",
        "考研",
        "英语",
        "历史",
        "哲学",
        "搞笑",
        "沙雕",
        "抽象",
        "段子",
        "脱口秀",
        "电影",
        "美剧",
        "动漫",
        "二次元",
        "混剪",
        "游戏日常",
        "男士",
        "男装",
        "男模",
        "男舞",
        "男团",
        "搏击",
        "散打",
        "拳馆",
        "教学",
        "舞蹈队",
        "花絮",
        "相亲",
        "求婚",
        "婚礼",
        "婆婆",
        "老公",
        "男友",
        "男朋友",
        "女朋友",
        "陪玩",
        "AI绘画",
        "ai绘画",
        "比赛现场",
        "国标",
        "拉丁",
    ];
    const HOT_WHY: &str = "必须带妹子/颜值/身材信号（标签 3 分或文案 1 分）；再按 舞蹈 2 分 · 瑜伽/健身 1 分 加分，<3 分不收；带否定词的一律不要";

    let words = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<String>>();
    vec![CatEntry {
        key: "hot".to_string(),
        label: "分类".to_string(),
        rule: Rule {
            tags: words(HOT_TAGS),
            kw: words(HOT_KW),
            dance: words(HOT_DANCE),
            fit: words(HOT_FIT),
            neg: words(HOT_NEG),
            w_tag: 3,
            w_kw: 0,
            w_dance: 2,
            w_fit: 1,
            min: 3,
            author_score: 1,
            cap: 300,
            hint: String::new(),
            label: "分类".to_string(),
            why: Some(HOT_WHY.to_string()),
        },
    }]
}

// ---------------------------------------------------------------------------
// load_categories
// ---------------------------------------------------------------------------

/// `rule[f]` for a word list: missing / null → `[]`; a JSON string iterates as
/// its characters in Python, so mirror that; numbers are stringified.
fn words_field(v: Option<&Value>) -> Vec<String> {
    match v {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) => items.iter().map(py_str).collect(),
        Some(Value::String(s)) => s.chars().map(|c| c.to_string()).collect(),
        Some(other) => vec![py_str(other)],
    }
}

/// `rule[f]` for one of the numeric fields: keep the JSON number, coerce
/// strings/bools, fall back to `default` for anything else.
fn num_field(v: Option<&Value>, default: i64) -> i64 {
    match v {
        None | Some(Value::Null) => default,
        Some(Value::Bool(b)) => {
            if *b {
                1
            } else {
                0
            }
        }
        Some(Value::Number(n)) => int_of(Some(&Value::Number(n.clone()))),
        Some(Value::String(s)) => s
            .trim()
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .map(|f| f.trunc() as i64)
            .unwrap_or(default),
        _ => default,
    }
}

/// A user rule from `categories.json`: defaults filled in for missing fields
/// (**no** inheritance from the built-in rule of the same id).
fn user_rule(label: &str, obj: &Map<String, Value>) -> Rule {
    let mut r = Rule::default();
    r.tags = words_field(obj.get("tags"));
    r.kw = words_field(obj.get("kw"));
    r.dance = words_field(obj.get("dance"));
    r.fit = words_field(obj.get("fit"));
    r.neg = words_field(obj.get("neg"));
    r.w_tag = num_field(obj.get("w_tag"), 3);
    r.w_kw = num_field(obj.get("w_kw"), 0);
    r.w_dance = num_field(obj.get("w_dance"), 2);
    r.w_fit = num_field(obj.get("w_fit"), 1);
    r.min = num_field(obj.get("min"), 3);
    r.author_score = num_field(obj.get("author_score"), 1);
    // `rule["cap"] = int(c.get("cap", 300))` — applied after the defaults loop.
    r.cap = num_field(obj.get("cap"), 300);
    r.hint = match obj.get("hint") {
        None | Some(Value::Null) => String::new(),
        Some(v) => py_str(v),
    };
    r.label = label.to_string();
    r.why = None;
    r
}

/// Merge built-in categories with `categories.json` (`load_categories`).
pub fn load_categories(categories_file: &Path) -> Vec<CatEntry> {
    let mut merged: IndexMap<String, CatEntry> = IndexMap::new();
    for c in builtin_cats() {
        merged.insert(c.key.clone(), c);
    }

    let raw = lb_core::jsonio::read_json(categories_file).ok().flatten();
    let user_cats: Vec<Value> = raw
        .as_ref()
        .and_then(|v| match v {
            Value::Object(o) => o.get("categories"),
            _ => None,
        })
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();

    for c in &user_cats {
        let obj = match c {
            Value::Object(o) => o,
            _ => continue,
        };
        // `if not isinstance(c, dict) or not c.get("id"): continue`
        if !obj.get("id").map(truthy).unwrap_or(false) {
            continue;
        }
        let cid = py_str(obj.get("id").unwrap()).trim().to_string();
        if cid.is_empty() || cid.starts_with('_') {
            continue;
        }
        // rule["label"] = c.get("label", cid)
        let label = match obj.get("label") {
            None => cid.clone(),
            Some(v) => py_str(v),
        };
        let rule = user_rule(&label, obj);
        merged.insert(
            cid.clone(),
            CatEntry {
                key: cid,
                label,
                rule,
            },
        );
    }

    // Built-ins keep their positions; ids only present in the file come after.
    let mut result: Vec<CatEntry> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for key in builtin_cat_keys() {
        if let Some(entry) = merged.get(key) {
            result.push(entry.clone());
            seen.insert(key.to_string());
        }
    }
    for (key, entry) in &merged {
        if !seen.contains(key) {
            result.push(entry.clone());
        }
    }
    result
}

// ---------------------------------------------------------------------------
// scoring (_cat_hits)
// ---------------------------------------------------------------------------

/// Lower-cased word lists, computed once per rule.
struct Lowered {
    tags: Vec<String>,
    kws: Vec<String>,
    dncs: Vec<String>,
    fits: Vec<String>,
    negs: Vec<String>,
}

impl Lowered {
    fn new(rule: &Rule) -> Lowered {
        let low = |v: &[String]| v.iter().map(|t| t.to_lowercase()).collect::<Vec<String>>();
        Lowered {
            tags: low(&rule.tags),
            kws: low(&rule.kw),
            dncs: low(&rule.dance),
            fits: low(&rule.fit),
            negs: low(&rule.neg),
        }
    }
}

/// `(hits, score, strong)` when the row passes the rule, else `None`.
fn score(desc: &str, author: &str, rule: &Rule, l: &Lowered) -> Option<(Vec<String>, i64, bool)> {
    let mut hits: Vec<String> = Vec::new();
    let mut score = 0i64;
    let mut girl = false;

    for t in &l.tags {
        if desc.contains(t.as_str()) {
            score += rule.w_tag;
            girl = true;
            hits.push(t.clone());
        }
    }
    for t in &l.kws {
        // 同一段词不重复计
        if !desc.contains(t.as_str()) || hits.iter().any(|h| h == t) {
            continue;
        }
        score += rule.w_kw;
        girl = true;
        hits.push(t.clone());
    }
    for t in &l.dncs {
        if desc.contains(t.as_str()) && !hits.iter().any(|h| h == t) {
            score += rule.w_dance;
            hits.push(t.clone());
        }
    }
    for t in &l.fits {
        if desc.contains(t.as_str()) && !hits.iter().any(|h| h == t) {
            score += rule.w_fit;
            hits.push(t.clone());
        }
    }
    let in_author = l
        .tags
        .iter()
        .chain(l.kws.iter())
        .chain(l.dncs.iter())
        .chain(l.fits.iter())
        .any(|t| author.contains(t.as_str()));
    if in_author {
        score += rule.author_score;
    }
    if !girl || score < rule.min {
        return None;
    }
    if l.negs.iter().any(|t| desc.contains(t.as_str())) {
        return None;
    }
    // 文案里就写着妹子/舞蹈的排前面
    let strong = l
        .tags
        .iter()
        .chain(l.dncs.iter())
        .any(|t| desc.contains(t.as_str()));
    Some((hits, score, strong))
}

fn hit_value(hits: &[String]) -> Value {
    Value::Array(
        hits.iter()
            .take(5)
            .map(|h| Value::String(h.clone()))
            .collect(),
    )
}

/// Score rows against one rule; returns clones with `hit`/`cat` set, sorted.
pub fn cat_hits(rows: &[Row], rule: &Rule) -> Vec<Row> {
    let l = Lowered::new(rule);
    let mut picked: Vec<((i64, i64, i64), Row)> = Vec::new();
    for r in rows.iter() {
        let desc = py_str_or_empty(r.get("desc")).to_lowercase();
        let author = py_str_or_empty(r.get("author")).to_lowercase();
        let Some((hits, score, strong)) = score(&desc, &author, rule, &l) else {
            continue;
        };
        let mut row = r.clone();
        row.insert("hit".to_string(), hit_value(&hits));
        row.insert("cat".to_string(), Value::String(rule.label.clone()));
        let seq = int_of(row.get("seq"));
        picked.push(((if strong { -1 } else { 0 }, -score, seq), row));
    }
    picked.sort_by(|a, b| a.0.cmp(&b.0));
    picked.into_iter().map(|(_, row)| row).collect()
}

/// Shared-row version used by the builder.
pub fn cat_hits_shared(rows: &[SharedRow], rule: &Rule) -> Vec<SharedRow> {
    let l = Lowered::new(rule);
    let mut picked: Vec<((i64, i64, i64), SharedRow)> = Vec::new();
    for sr in rows.iter() {
        let (desc, author, seq) = {
            let r = sr.borrow();
            (
                py_str_or_empty(r.get("desc")).to_lowercase(),
                py_str_or_empty(r.get("author")).to_lowercase(),
                int_of(r.get("seq")),
            )
        };
        let Some((hits, score, strong)) = score(&desc, &author, rule, &l) else {
            continue;
        };
        {
            let mut r = sr.borrow_mut();
            r.insert("hit".to_string(), hit_value(&hits));
            r.insert("cat".to_string(), Value::String(rule.label.clone()));
        }
        picked.push((((if strong { -1 } else { 0 }), -score, seq), sr.clone()));
    }
    picked.sort_by(|a, b| a.0.cmp(&b.0));
    picked.into_iter().map(|(_, row)| row).collect()
}

// ---------------------------------------------------------------------------
// build_categories
// ---------------------------------------------------------------------------

/// Build every category's pick list. `excluded(key)` returns the ids removed
/// from that category's pool (the account's `exclude.json` ledger).
pub fn build_categories(
    fav: &[Row],
    like: &[Row],
    cats: &[CatEntry],
    excluded: &dyn Fn(&str) -> HashSet<String>,
) -> IndexMap<String, Vec<SharedRow>> {
    // One shared row per aweme_id (favorites first), `srcs` collecting sources.
    let mut by_id: IndexMap<String, SharedRow> = IndexMap::new();
    let mut order: Vec<String> = Vec::new();
    for (rows, src) in [(fav, "收藏"), (like, "喜欢")] {
        for r in rows {
            let aid = match r.get("aweme_id") {
                Some(Value::String(s)) => s.clone(),
                Some(other) => py_str(other),
                None => continue,
            };
            if let Some(existing) = by_id.get(&aid) {
                let mut row = existing.borrow_mut();
                match row.get_mut("srcs") {
                    Some(Value::Array(a)) => a.push(Value::String(src.to_string())),
                    _ => {
                        row.insert(
                            "srcs".to_string(),
                            Value::Array(vec![Value::String(src.to_string())]),
                        );
                    }
                }
                continue;
            }
            let mut row = r.clone();
            // window 用发布月份：'2026-12-14 20:44' -> '2026-12-01 ~ 2026-12-31'
            let t = py_str_or_empty(row.get("publish")).replace(' ', "-");
            let time_window = if t.chars().count() >= 7 {
                let head: String = t.chars().take(7).collect();
                format!("{head}-01 ~ {head}-31")
            } else {
                "时间未知".to_string()
            };
            row.insert("time_window".to_string(), Value::String(time_window));
            row.insert(
                "srcs".to_string(),
                Value::Array(vec![Value::String(src.to_string())]),
            );
            by_id.insert(aid.clone(), Rc::new(RefCell::new(row)));
            order.push(aid);
        }
    }
    let base: Vec<SharedRow> = order.iter().filter_map(|a| by_id.get(a).cloned()).collect();

    let mut bins: IndexMap<String, Vec<SharedRow>> = IndexMap::new();
    for cat in cats {
        // 每个分类 key 各自摘掉自己账本里「移出」过的 id
        let gone = excluded(&cat.key);
        let pool: Vec<SharedRow> = if gone.is_empty() {
            base.clone()
        } else {
            base.iter()
                .filter(|sr| {
                    let r = sr.borrow();
                    let aid = match r.get("aweme_id") {
                        Some(Value::String(s)) => s.clone(),
                        Some(other) => py_str(other),
                        None => String::new(),
                    };
                    !gone.contains(&aid)
                })
                .cloned()
                .collect()
        };
        let picked = cat_hits_shared(&pool, &cat.rule);
        for sr in &picked {
            let sources = {
                let r = sr.borrow();
                match r.get("srcs") {
                    Some(Value::Array(a)) => a
                        .iter()
                        .map(|v| match v {
                            Value::String(s) => s.clone(),
                            other => py_str(other),
                        })
                        .collect::<Vec<String>>()
                        .join("+"),
                    _ => String::new(),
                }
            };
            sr.borrow_mut()
                .insert("sources".to_string(), Value::String(sources));
        }
        bins.insert(cat.key.clone(), picked);
    }
    bins
}
