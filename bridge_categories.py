# -*- coding: utf-8 -*-
"""分类规则（`categories.json`）的读写 + 重建触发。

页面是 file://，一个文件都不写 —— 所以「改规则 / 加标签 / 删标签」的落盘全在本地进程做，
链路跟「移出」（bridge_exclude.py）、回收站（recycle.json）完全同一套分工：

    页面「分类」行右侧的「规则」/「＋ 标签」/ 标签上的 ×
        → POST http://127.0.0.1:9021/cats（或 /cats/delete）   ← play_resolve.py
        → 写 categories.json                                    ← 这里
        → POST /cats/rebuild → douyin_lib.py --no-covers        ← 重建（页面 20 秒内自己刷新）

为什么重建走 `--no-covers`：封面早就落到本地 covers/ 了，改规则只影响挑哪些条目、
怎么分批。跳过补封面 = 不联网、几秒就能出新页面。`douyin_lib.fingerprint()` 已经把
categories.json 的内容算进去了，所以规则一改，增量重建也不会被误跳过。

写盘用「临时文件 + os.replace」（同 exclude.json）：中途断电不会留下半个 JSON 把整页搞坏。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from bridge_ledger import lock_for
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bridge_paths import DATA, CATEGORIES, local_call
FILE = CATEGORIES
LOG = DATA / "cats_rebuild.log"

# 页面表单里的四张词表 + 五个数值字段，跟 categories.json / douyin_lib.load_categories 对齐
WORDS = ("tags", "kw", "dance", "fit", "neg")
NUMS = ("w_tag", "w_kw", "w_dance", "w_fit", "min", "author_score", "cap")
DEFAULTS = {"w_tag": 3, "w_kw": 0, "w_dance": 2, "w_fit": 1,
            "min": 3, "author_score": 1, "cap": 300}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

DOC = ("Bridge 分类规则。每个分类对象包含：id（页面 tab 子标签 key，必须唯一，小写字母/数字/下划线/短横）、"
       "label（显示名）、tags/kw/dance/fit（可选词表，子串匹配）、neg（否定词，命中一票否决）、"
       "w_tag/w_kw/w_dance/w_fit（权重）、min（总分门槛，默认 3）、author_score（作者名命中加分）、"
       "cap（每批上限）、hint（一句话说明）。所有词表都做小写子串匹配。"
       "页面里「分类」行右侧的「规则」按钮可直接改这份文件，保存后自动重建。")
USAGE = ("程序启动时读取此文件；不存在的字段用内置默认值。内置分类（hot）可以在规则面板里"
         "「恢复内置规则」回到代码里的默认表；自定义分类可以在「分类」行上点标签右侧的 × 删除。")

# ThreadingHTTPServer 会在不同线程上同时处理页面写入：整个读-改-写要串行
_LOCK = threading.RLock()
_last_rebuild = 0.0


def _load_file() -> dict:
    """读 categories.json；不存在 / 坏了 → 空表（不让页面编辑功能被一个坏文件卡死）。"""
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cats = raw.get("categories")
            if not isinstance(cats, list):
                raw["categories"] = []
            return raw
    except Exception:
        pass
    return {"_doc": DOC, "_usage": USAGE, "categories": []}


def _save_file(raw: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    raw.setdefault("_doc", DOC)
    raw.setdefault("_usage", USAGE)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=FILE.name + ".",
                                         suffix=".tmp", dir=FILE.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(raw, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, FILE)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _entry(cid: str, label: str, rule: dict, builtin: bool, overridden: bool) -> dict:
    """把 (key, label, rule) 摊平成页面表单能直接用的对象（不丢字段、顺序稳定）。"""
    out = {"id": cid, "label": label or cid,
           "hint": rule.get("hint") or rule.get("why") or "",
           "builtin": bool(builtin), "overridden": bool(overridden)}
    for f in WORDS:
        v = rule.get(f)
        out[f] = [str(x) for x in v] if isinstance(v, (list, tuple)) else []
    for f in NUMS:
        try:
            out[f] = int(rule.get(f, DEFAULTS[f]))
        except Exception:
            out[f] = DEFAULTS[f]
    return out


def state() -> list:
    """合并后的分类规则（内置 + categories.json），页面「规则」面板读它。"""
    result = local_call('rules', {}, base=FILE.parent.resolve())
    if result is not None:
        return result
    import douyin_lib as dl
    overridden = set()
    for c in _load_file().get("categories", []):
        if isinstance(c, dict) and c.get("id"):
            overridden.add(str(c["id"]).strip())
    out = []
    for key, label, rule in dl.load_categories(FILE):
        out.append(_entry(key, label, rule, key in dl._BUILTIN_CATS, key in overridden))
    return out


def _find(cid: str):
    for e in state():
        if e["id"] == cid:
            return e
    return None


def _norm_id(v) -> str:
    cid = str(v or "").strip().lower()
    if not ID_RE.match(cid):
        raise ValueError("分类 key 只能用小写字母 / 数字 / 下划线 / 短横，1-32 位")
    return cid


def _words(v) -> list:
    """词表：接受数组，也接受「逗号 / 顿号 / 换行」分隔的字符串（页面 textarea 原样传）。"""
    if v is None:
        return []
    if isinstance(v, str):
        parts = re.split(r"[,，、\n\r\t]+", v)
    elif isinstance(v, (list, tuple)):
        parts = list(v)
    else:
        parts = [v]
    out, seen = [], set()
    for p in parts:
        t = str(p or "").strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t[:40])
    return out[:400]


def _num(field, v) -> int:
    try:
        n = int(float(str(v).strip()))
    except Exception:
        n = DEFAULTS[field]
    if field == "cap":
        return max(20, min(2000, n))
    if field == "min":
        return max(1, min(500, n))
    return max(0, min(100, n))


def save(payload: dict) -> dict:
    """新增 / 修改一条分类规则，返回写好的那条（页面拿它回填）。

    以「当前合并后的规则」为底，只覆盖 payload 里出现的字段 —— 这样页面哪怕只传
    label + min，也不会把内置 hot 那四张词表冲成空表（load_categories 对用户 hot
    是「缺字段 = 空表」，所以写盘时必须写全）。
    """
    cid = _norm_id(payload.get("id"))
    if cid in {'fav', 'like', 'bin', 'constructor', 'prototype'}:
        raise ValueError('分类 key 与保留名称冲突')
    result = local_call('save', payload, base=FILE.parent.resolve())
    if result is not None:
        return result
    with lock_for(FILE.parent / "douyin_data" / "exclude.json"), _LOCK:
        return _save_rule(cid, payload)


def _draft_rule(cid, payload):
    cur = _find(cid) or dict({"id": cid, "label": cid, "hint": "", "builtin": False,
                              "overridden": False, **{f: [] for f in WORDS}, **DEFAULTS})
    entry = dict(cur)
    if payload.get("label") is not None:
        lab = str(payload["label"]).strip()[:24]
        entry["label"] = lab or cid
    if payload.get("hint") is not None:
        entry["hint"] = str(payload["hint"]).strip()[:300]
    for f in WORDS:
        if f in payload:
            entry[f] = _words(payload[f])
    for f in NUMS:
        if f in payload:
            entry[f] = _num(f, payload[f])
    return entry


def _save_rule(cid, payload):
    entry = _draft_rule(cid, payload)
    raw = _load_file()
    cats = [c for c in raw.get("categories", []) if isinstance(c, dict)]
    row = {"id": cid, "label": entry["label"], "hint": entry["hint"]}
    for f in WORDS:
        row[f] = entry[f]
    for f in NUMS:
        row[f] = entry[f]
    for i, c in enumerate(cats):
        if str(c.get("id") or "").strip() == cid:
            cats[i] = row
            break
    else:
        cats.append(row)
    raw["categories"] = cats
    _save_file(raw)
    return _find(cid) or entry


def preview(payload: dict) -> dict:
    """Read account-scoped inputs using the builder's normalization and scorer."""
    if DATA == FILE.parent / 'douyin_data':
        result = local_call('preview', payload, base=FILE.parent.resolve())
        if result is not None:
            return result
    import bridge_exclude
    import douyin_lib as dl

    cid = _norm_id(payload.get("id"))
    with _LOCK:
        rule = _draft_rule(cid, payload)
    fav = dl.load_rows(DATA / "favorites.json", "fav")
    like = dl.load_rows(DATA / "likes.json", "like")
    dl.move_to_bin(fav, like)
    removed = bridge_exclude.ids(cid)
    # The builder uses the first occurrence of each ID, with favorites first.
    rows = {}
    for source in (fav, like):
        for row in source:
            aid = row["aweme_id"]
            if aid not in removed:
                rows.setdefault(aid, row)
    if payload.get("suggestions") is True:
        return {"suggestions": _suggestions(rows.values(), rule)}

    hits = dl._cat_hits(rows.values(), rule)
    return {"count": len(hits), "samples": [
        {"id": row["aweme_id"], "title": row["desc"], "author": row["author"], "hit": row["hit"]}
        for row in hits[:5]
    ]}


_HASHTAG = re.compile(r"[#＃]([^\W_][\w-]{1,39})")
_TITLE_WORD = re.compile(r"[^\W_]+")


def _suggestions(rows, rule):
    """Rank terms by distinct works, preferring the draft name when present."""
    tags, words = Counter(), Counter()
    label = rule["label"].lower()
    named = len(label) >= 2 and label != rule["id"] and _words(label) == [label]
    used = {term.lower() for term in rule["tags"] + rule["kw"]}
    for row in rows:
        desc = row["desc"].lower()
        tags.update(set(_HASHTAG.findall(desc)))
        title = _HASHTAG.sub(" ", desc)
        tokens = {term for term in _TITLE_WORD.findall(title) if 2 <= len(term) <= 20}
        if named and label in title:
            tokens.add(label)
        words.update(tokens)
    candidates = [
        (term, count, source)
        for source, counts in (("tag", tags), ("title", words))
        for term, count in counts.items()
        if term not in used and (source == "tag" or (term not in tags and (count >= 2 or term == label)))
    ]
    candidates.sort(key=lambda item: (
        not (named and label in item[0]),
        -item[1], item[2], item[0],
    ))
    return [{"term": term, "count": count, "source": source}
            for term, count, source in candidates[:8]]


def delete(cid) -> dict:
    """从 categories.json 里删掉一个分类。

    内置分类（hot）删掉 = 回退到代码里的内置规则（它永远会被合并回来），
    所以对内置分类这个动作叫「恢复内置规则」；自定义分类删掉就真的没了。
    """
    cid = _norm_id(cid)
    result = local_call('delete', {'id': cid}, base=FILE.parent.resolve())
    if result is not None:
        return result
    with lock_for(FILE.parent / "douyin_data" / "exclude.json"), _LOCK:
        raw = _load_file()
        cats = [c for c in raw.get("categories", []) if isinstance(c, dict)]
        keep = [c for c in cats if str(c.get("id") or "").strip() != cid]
        removed = len(keep) != len(cats)
        if removed:
            raw["categories"] = keep
            _save_file(raw)
    left = state()
    return {"ok": True, "removed": removed, "id": cid,
            "builtin": any(e["id"] == cid and e["builtin"] for e in left),
            "cats": left}


def rebuild(delay_guard: float = 8.0) -> bool:
    """起一个隐藏进程跑 douyin_lib.py --no-covers，按新规则重建 Bridge.html。

    8 秒内重复请求直接忽略（保存完马上又点保存时别叠两个重建）。
    返回 True = 这次真的起了；False = 刚起过（页面按「已经在重建」处理即可）。
    """
    global _last_rebuild
    with _LOCK:
        now = time.time()
        if now - _last_rebuild < delay_guard:
            return False
        _last_rebuild = now
    from bridge_paths import ACCOUNT
    cmd = [sys.executable, str(HERE / "bridge_accounts.py"), "rebuild", "--account", ACCOUNT]
    kwargs = {"cwd": str(HERE)}
    if os.name == "nt":
        # CREATE_NO_WINDOW(0x08000000) 隐藏控制台；DETACHED_PROCESS(0x8) 别跟着父进程退出
        kwargs["creationflags"] = 0x08000000 | 0x00000008
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        log = LOG.open("ab")
    except Exception:
        log = subprocess.DEVNULL
    try:
        subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         close_fds=True, **kwargs)
    except Exception:
        if log is not subprocess.DEVNULL:
            try:
                log.close()
            except Exception:
                pass
        raise
    return True


if __name__ == "__main__":
    # 命令行自检：列规则 / 改一条 / 删一条
    a = sys.argv[1:]
    if not a:
        for e in state():
            print("{id:14s} {label}  tags={t} kw={k} neg={n} w={w_tag}/{w_kw}/{w_dance}/{w_fit} min={min} cap={cap}{b}".format(
                id=e["id"], label=e["label"], t=len(e["tags"]), k=len(e["kw"]), n=len(e["neg"]),
                w_tag=e["w_tag"], w_kw=e["w_kw"], w_dance=e["w_dance"], w_fit=e["w_fit"],
                min=e["min"], cap=e["cap"], b="  [内置]" if e["builtin"] else ""))
        sys.exit(0)
    if a[0] == "rm" and len(a) > 1:
        print(delete(a[1]))
    elif a[0] == "rebuild":
        print("已起重建" if rebuild() else "刚重建过，忽略")
    else:
        print(__doc__)
