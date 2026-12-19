# -*- coding: utf-8 -*-
"""库热更新自检：合成页面 + node --check + 无头 Edge 实测。

验四件事：
  1) __SHELL__ 正确替换，页面脚本与 Bridge-data.js 语法合法；
  2) 用户正忙时只弹胶囊，偷偷换数据 = 失败；
  3) 空闲时换数据：数据换新、滚动与视野锚点不动、页面没有重新导航、
     已移出的条目不会复活、贯通视图的批次下标跟着前移（新批插在最前）；
  4) 壳版本变了必须退回整页重载（换数据救不了旧代码）。
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bridge_frontend import load_template            # noqa: E402
from bridge_security import html_json, render_page   # noqa: E402

SHELL = "shellfixture1"
CAP = 30


def rows(n, start=1):
    out = []
    for i in range(start, start + n):
        out.append({"aweme_id": str(i), "seq": i, "desc": "d%d" % i, "author": "a%d" % i,
                    "author_uid": "u%d" % i, "publish": "2026-12-01 10:00",
                    "digg": i, "duration_ms": 12000, "media_kind": "video", "dur": 12,
                    "url": "https://www.douyin.com/video/%d" % i,
                    "cover": "", "window": "2026-12-01 ~ 2026-12-02", "q": "2026Q4"})
    return out


def batches(rows_):
    """按 CAP 切批，顺序就是给出的顺序（调用方决定哪批更新）。"""
    out = []
    for i in range(0, len(rows_), CAP):
        part = rows_[i:i + CAP]
        out.append({"name": "2026-12-0%d" % (1 + i // CAP), "q": "2026Q4",
                    "part": 1 + i // CAP, "parts": (len(rows_) + CAP - 1) // CAP,
                    "count": len(part), "ids": [r["aweme_id"] for r in part]})
    return out


def payload(build, fav_rows, like_rows, fav_batches=None):
    return {"build": build, "shell": SHELL, "snapshot": "2026-12-12 21:00",
            "data": {"fav": fav_rows, "hot": [], "like": like_rows, "bin": []},
            "batches": {"fav": fav_batches or batches(fav_rows),
                        "like": batches(like_rows), "hot": [], "bin": []},
            "cats": {"hot": {"label": "分类", "hint": "", "count": 0, "builtin": True}}}


def batch_of(name, ids):
    return {"name": name, "q": "2026Q4", "part": 1, "parts": 1,
            "count": len(ids), "ids": [str(i) for i in ids]}


def node_check(path):
    p = subprocess.run(["node", "--check", str(path)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=120)
    if p.returncode != 0:
        raise SystemExit("node --check 失败 %s\n%s" % (path.name, (p.stderr or p.stdout)[:2000]))


def main():
    template = load_template()
    if "__SHELL__" not in template:
        raise SystemExit("模板里没有 __SHELL__ 占位符")

    # 收藏 2 批（1-30 / 31-60）；新库在最前面插一批（900、901），老的 1-30 变第 2 批
    p0 = payload(7, rows(60), rows(30, start=100))
    html = render_page(template, data=p0["data"], batches=p0["batches"], cats=p0["cats"],
                       protocol="tiktokbridge:update", build=p0["build"],
                       snapshot=p0["snapshot"], favicon="", mark="", shell=SHELL)
    if "__SHELL__" in html:
        raise SystemExit("__SHELL__ 没有被替换")

    work = Path(tempfile.mkdtemp(prefix="hotreload-", dir=str(HERE / "_runs")))
    page = work / "Bridge.html"
    page.write_text(html, encoding="utf-8")

    # 新的一批整批插在最前面（新的季度/批次就是这样出现的），老的两批内容不变、下标后移
    p1 = payload(8, rows(2, start=900) + rows(60), rows(31, start=100),
                 fav_batches=[batch_of("2026-12-12", [900, 901]),
                              batch_of("2026-12-01", range(1, 31)),
                              batch_of("2026-11-01", range(31, 61))])
    data_file = work / "Bridge-data.js"
    data_file.write_text("window.__BRIDGE_DATA=" + html_json(p1) + ";\n", encoding="utf-8")

    blocks = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S | re.I)
    inline = work / "inline.js"
    inline.write_text("\n;\n".join(blocks), encoding="utf-8")
    node_check(inline)
    node_check(data_file)
    print("OK 语法：%d 个 script 块 + Bridge-data.js" % len(blocks))

    try:
        from playwright.sync_api import sync_playwright
        from bridge_test_util import launch
    except Exception as exc:                                    # noqa: BLE001
        print("!! 没有 playwright，只做了语法检查：%s" % exc)
        return 0

    nav = {"count": 0, "js_errors": []}
    try:
        with sync_playwright() as pw:
            try:
                browser = launch(pw, headless=True)
            except Exception as exc:                            # noqa: BLE001
                print("!! 浏览器起不来，只做了语法检查：%s" % exc)
                return 0
            ctx = browser.new_context(viewport={"width": 1400, "height": 900})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: nav["js_errors"].append(str(e)))
            pg.on("framenavigated",
                  lambda f: nav.__setitem__("count", nav["count"] + 1) if f == pg.main_frame else None)
            pg.goto(page.as_uri())
            pg.wait_for_timeout(1200)

            before = pg.evaluate("""() => ({
                fav: DATA.fav.length, batches: BATCHES.fav.length, shell: SHELL_VER
            })""")
            if before["fav"] != 60 or before["batches"] != 2:
                raise SystemExit("首屏数据不对：%r / %r" % (before, nav["js_errors"][:4]))
            if before["shell"] != SHELL:
                raise SystemExit("壳版本没注入：%r" % before)

            # A) 用户正忙：只弹胶囊，不擅自动画面
            pill = pg.evaluate("""() => {
                lastAct = Date.now();
                requestRefresh(8);
                const p = document.querySelector('.fresh-pill');
                return {on: !!p && p.classList.contains('on'), build: dataBuild,
                        fav: DATA.fav.length};
            }""")
            pg.wait_for_timeout(300)
            if not pill["on"]:
                raise SystemExit("忙着的时候没弹胶囊：%r" % pill)
            if pill["build"] != 7 or pg.evaluate("() => DATA.fav.length") != 60:
                raise SystemExit("忙着的时候把数据换了：%r" % pill)
            pg.evaluate("() => { pendingBuild = 0; clearTimeout(applyTimer); hidePill(); }")

            # B) 空闲时换数据。滚到第 2 批里，换完必须还停在同一条上
            pg.evaluate("""() => {
                ST.fav.batch = 1;
                render();
                const sec = document.querySelector('.bsec[data-b="1"]');
                if (sec) window.scrollTo(0, sec.getBoundingClientRect().top + window.scrollY + 120);
            }""")
            pg.wait_for_timeout(600)

            result = pg.evaluate("""async () => {
                const s = document.createElement('script');
                s.src = './Bridge-data.js?t=' + Date.now();
                const loaded = new Promise((res, rej) => { s.onload = res; s.onerror = rej; });
                document.head.appendChild(s);
                await loaded;
                window.__marker = 'alive';
                EXC.add('5');                      // 这个会话里移出一条，换数据后不能复活
                const syBefore = window.scrollY;
                const anchorBefore = captureAnchor();
                const batchBefore = ST.fav.batch;
                const secsBefore = [...feedSecs.keys()].join(',');
                const batchIdxBefore = BATCHES.fav.length;
                applyPayload(window.__BRIDGE_DATA);
                await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                const node = anchorBefore && document.querySelector(
                    '#grid .card[data-id="' + anchorBefore.id + '"]');
                return {
                    fav: DATA.fav.length,
                    batches: BATCHES.fav.length,
                    resurrected: !!document.querySelector('#grid .card[data-id="5"]'),
                    build: dataBuild,
                    batchBefore: batchBefore,
                    secsBefore: secsBefore, batchIdxBefore: batchIdxBefore,
                    secsAfter: [...feedSecs.keys()].join(','),
                    batchAfter: ST.fav.batch,
                    syBefore: syBefore, syAfter: window.scrollY,
                    anchorBefore: anchorBefore,
                    anchorAfter: node ? {id: anchorBefore.id, top: node.getBoundingClientRect().top} : null
                };
            }""")
            pg.wait_for_timeout(250)
            markers = pg.evaluate("() => window.__marker || null")
            nav_before_c = nav["count"]

            # B2) 用户自建数据（最近播放 / 收藏夹）热换后按 id 保住，失效 vid 留占位（BR-0042）
            user = pg.evaluate("""() => {
                localStorage.setItem('bridge.recent', JSON.stringify([{id:'31',t:2},{id:'31',t:1},{id:'404',t:1}]));
                localStorage.setItem('bridge.clips', JSON.stringify({version:1,
                  folders:[{id:'f_a',name:'甲',order:0,createdAt:1},{id:'f_b',name:'乙',order:1,createdAt:1}],
                  items:[{vid:'31',folderId:'f_a',addedAt:1},{vid:'31',folderId:'f_b',addedAt:1},{vid:'404',folderId:'f_a',addedAt:1}]}));
                applyPayload(window.__BRIDGE_DATA);
                return {
                  recent: DATA.recent.map(d => d.aweme_id),
                  dead: DATA.recent.filter(d => d.dead).map(d => d.aweme_id),
                  clipFolders: CLIP_FOLDERS.map(f => f.id),
                  merged: DATA.one.map(d => d.aweme_id),
                  clipDead: DATA.one.filter(d => d.dead).map(d => d.aweme_id),
                  recentBatch: ST.recent.batch,
                  payloadKeys: Object.keys(window.__BRIDGE_DATA.data || {})
                };
            }""")
            pg.wait_for_timeout(200)

            # C) 壳版本变了：必须整页重载
            bad = json.loads(json.dumps(p1))
            bad.update({"build": 9, "shell": "othershell"})
            data_file.write_text("window.__BRIDGE_DATA=" + html_json(bad) + ";\n", encoding="utf-8")
            pg.evaluate("() => { pendingBuild = 9; applyPendingRefresh(); }")
            pg.wait_for_timeout(1800)
            reloaded = pg.evaluate("() => window.__marker || null")
            navs_after = nav["count"]
            browser.close()
    except SystemExit:
        raise

    problems = []
    if result["fav"] != 61:
        problems.append("换数据后收藏 %r 条，应为 61（62 条里移出 1 条）" % result["fav"])
    if result["batches"] != 3:
        problems.append("批次没跟着前移：%r 批，应为 3" % result["batches"])
    if result.get("resurrected"):
        problems.append("已移出的那条被新数据复活了")
    if result["build"] != 8:
        problems.append("dataBuild 没前进：%r" % result["build"])
    if result["batchBefore"] == result["batchAfter"]:
        problems.append("新批插在最前面，当前批下标应当后移：%r" % result["batchAfter"])
    if markers != "alive":
        problems.append("换数据时页面被整页重载了")
    if nav_before_c != 1:
        problems.append("换数据这一路上发生了 %d 次导航，应当只有首次加载" % nav_before_c)
    a0, a1 = result["anchorBefore"], result["anchorAfter"]
    if not a0 or not a1:
        problems.append("取不到视野锚点：%r / %r" % (a0, a1))
    elif abs(a0["top"] - a1["top"]) > 2:
        problems.append("锚点卡片漂了 %.1fpx" % (a1["top"] - a0["top"]))
    if result["syBefore"] != result["syAfter"]:
        problems.append("滚动位置跳了：%r -> %r" % (result["syBefore"], result["syAfter"]))
    if user["recent"] != ["31", "404"]:
        problems.append("热换后最近播放没按 id 保住 / 去重：%r" % user["recent"])
    if user["dead"] != ["404"]:
        problems.append("失效 vid 没有留灰卡占位：%r" % user["dead"])
    if user["clipFolders"] != ["one"] or sorted(user["merged"]) != ["31", "404"] or user["clipDead"] != ["404"]:
        problems.append("收藏夹热换后没保住：%r" % user)
    if user["recentBatch"] != 0:
        problems.append("最近播放批次锚点没复位：%r" % user["recentBatch"])
    if "recent" in user["payloadKeys"] or "clips" in user["payloadKeys"]:
        problems.append("构建载荷里出现了用户自建数据：%r" % user["payloadKeys"])
    if reloaded is not None:
        problems.append("壳版本变了却没整页重载（marker 还在）")
    if navs_after <= nav_before_c:
        problems.append("壳版本变了但导航次数没增加：%r" % navs_after)

    print("页面实测：收藏 %d 条 / %d 批，批次 %s -> %s，滚动 %s -> %s，锚点 %r -> %r，"
          "换数据导航 %d 次 / 壳变更后 %d 次"
          % (result["fav"], result["batches"], result["batchBefore"], result["batchAfter"],
             result["syBefore"], result["syAfter"], result["anchorBefore"],
             result["anchorAfter"], nav_before_c, navs_after))
    if nav["js_errors"]:
        print("JS 错误：%s" % nav["js_errors"][:4])
    if problems:
        print("!! 失败：" + "；".join(problems))
        return 2
    print("OK 热更新：空闲时原地换数据（不重载、不跳、批次跟着走），忙时只提示，壳变更才整页重载")
    return 0


if __name__ == "__main__":
    sys.exit(main())
