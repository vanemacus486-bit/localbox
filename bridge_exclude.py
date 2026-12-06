# -*- coding: utf-8 -*-
"""分类页「移出」的账本：`douyin_data/exclude.json`。

为什么要这张表：CATEGORIES 的规则再好也会挑进男的。人工看到一张不对的，点一下「移出」
（或按 X）就把它从分类里摘掉，而且**记得住** —— 下次重建连计数和批次一起变。

链路（跟回收站 recycle.json 一模一样的分工）：

    页面（file://，一个文件都不写）
      点「移出」 → POST http://127.0.0.1:9021/exclude      ← play_resolve.py
                    → 写 douyin_data/exclude.json          ← 这里
      下次 douyin_lib.py 重建 → 按表从分类池里剔除

    格式：{"hot": {"<aweme_id>": {"at": "2026-10-25 18:30", "author": "…", "desc": "…"}}}
    用 tab 名（hot = 分类栏）当第一层，将来别的栏要排也能直接加，不用改格式。

写盘用「临时文件 + os.replace」：中途断电也不会留下半个 JSON 把整页搞坏。
"""
from __future__ import annotations

import json
import os
import time
import tempfile
import bridge_ledger
from pathlib import Path

HERE = Path(__file__).resolve().parent
from bridge_paths import DATA
EXCLUDE = DATA / "exclude.json"
TAB = "hot"                       # 分类栏在页面里的 tab 名
# Shared with the manager and playback worker, including independent processes.
# Resolve the path per call so account-scoped imports and temporary fixtures agree.


def _load_raw() -> dict:
    if not EXCLUDE.exists():
        return {}
    try:
        d = json.loads(EXCLUDE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_raw(d: dict) -> None:
    EXCLUDE.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=EXCLUDE.name + ".",
                                         suffix=".tmp", dir=EXCLUDE.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, EXCLUDE)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def load(tab: str = TAB) -> dict:
    """{aweme_id: {at, author, desc}}；坏了就当空表（一份人工黑名单丢了也不致命）。"""
    d = _load_raw().get(tab)
    return d if isinstance(d, dict) else {}


def ids(tab: str = TAB) -> set:
    return set(load(tab).keys())


def count(tab: str = TAB) -> int:
    return len(load(tab))


def items(tab: str = TAB) -> list:
    """[{id, at, author, desc}]，新的在前 —— 页面「设置 → 已移出」列表用。"""
    rows = [dict(v, id=k) for k, v in load(tab).items()]
    rows.sort(key=lambda r: (r.get("at") or ""), reverse=True)
    return rows


def add(aweme_id: str, author: str = "", desc: str = "", tab: str = TAB) -> int:
    """记一条（重复记不叠加），返回这张表现在的条数。"""
    aid = str(aweme_id or "").strip()
    if not aid:
        raise ValueError("empty aweme_id")
    with bridge_ledger.lock_for(EXCLUDE):
        raw = _load_raw()
        book = raw.get(tab) if isinstance(raw.get(tab), dict) else {}
        book[aid] = {
            "at": time.strftime("%Y-%m-%d %H:%M"),
            "author": (author or "")[:60],
            "desc": (desc or "")[:80],
        }
        raw[tab] = book
        _save_raw(raw)
        return len(book)


def remove(aweme_id: str, tab: str = TAB) -> int:
    """撤销一条，返回剩下几条。"""
    aid = str(aweme_id or "").strip()
    with bridge_ledger.lock_for(EXCLUDE):
        raw = _load_raw()
        book = raw.get(tab)
        if isinstance(book, dict) and aid in book:
            book.pop(aid, None)
            raw[tab] = book
            _save_raw(raw)
        return len(load(tab))


if __name__ == "__main__":
    import sys
    a = sys.argv[1:]
    if not a:
        print("exclude.json 现有 {} 条：".format(count()))
        for aid, e in load().items():
            print(" ", aid, e.get("at"), e.get("author"))
        sys.exit(0)
    if a[0] == "add" and len(a) > 1:
        print("现在共", add(a[1], a[2] if len(a) > 2 else ""), "条")
    elif a[0] == "rm" and len(a) > 1:
        print("现在共", remove(a[1]), "条")
    else:
        print(__doc__)
