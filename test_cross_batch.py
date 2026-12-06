# -*- coding: utf-8 -*-
"""验收：顺序播放跨批次（本季→下一季、本年→上一年）+ 跨批预载 + 手动箭头跨批。

前提：解析服务在跑。用法：venv\\Scripts\\python.exe test_cross_batch.py
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = str(Path(__file__).resolve().parent)
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")


def snap(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video');
        const pre = document.querySelector('#prebox video');
        const list = visible();
        const batch = ST[tab].batch;
        return {aid: v ? v.dataset.aid : null, rs: v ? v.readyState : null, paused: v ? v.paused : null,
                idx: list.findIndex(d => v && d.aweme_id === v.dataset.aid), inBatch: list.length,
                batch: batch, batchQ: (BATCHES[tab][batch] || {}).q, nBatch: BATCHES[tab].length,
                firstOfNext: (BATCHES[tab][batch+1] && BATCHES[tab][batch+1].items[0]) ? BATCHES[tab][batch+1].items[0].aweme_id : null,
                firstOfPrev: (BATCHES[tab][batch-1] && BATCHES[tab][batch-1].items.slice(-1)[0]) ? BATCHES[tab][batch-1].items.slice(-1)[0].aweme_id : null,
                pre: pre ? pre.dataset.aid : null, preRs: pre ? pre.readyState : null,
                want: (nextForPlay(v ? v.dataset.aid : null) || {}).id || null,
                stat: document.getElementById('plstat').textContent,
                where: document.getElementById('where').innerText.replace(/\\n/g, ' '),
                // 侧栏「上一条 / 下一条」按钮 2026-10-28 已移除（改用 ←/→ 键），这里取不到就留空
                prevDis: (document.getElementById('plprev') || {}).disabled,
                nextDis: (document.getElementById('plnext') || {}).disabled};
    }""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    # 批次顺序体检：找「最后一个 2026 的批次」看它后面是不是 2025（年份边界）
    print("批次顺序：", json.dumps(p.evaluate("""() => {
        const q = BATCHES.fav.map(b => b.q);
        const i = q.findIndex((x, k) => x.startsWith('2026') && !(q[k+1] || '').startsWith('2026'));
        return {批次表: q.slice(0, 8), 末个2026: q[i], 其后: q[i+1], 其前: q[i-1]};
    }"""), ensure_ascii=False))

    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    p.wait_for_timeout(2500)

    # 走到本批最后一条
    for _ in range(30):
        s = snap(p)
        if s["idx"] == s["inBatch"] - 1:
            break
        p.keyboard.press("ArrowRight")       # 侧栏 › 按钮已移除（2026-10-28），改用键盘
        p.wait_for_timeout(1600)
    s = snap(p)
    print("① 到本批最后一条：", json.dumps({k: s[k] for k in ("aid", "idx", "inBatch", "batch", "batchQ",
                                                          "where")}, ensure_ascii=False))
    # 按钮已移除（2026-10-28），不再看置灰；改看 nextForPlay 仍指向下一批第一条
    print("   批边界仍有下一条:", bool(s["want"]), "| nextForPlay 指向下一批第一条:",
          s["want"] == s["firstOfNext"], "| 预载已跨批:", s["pre"] == s["firstOfNext"], "| 预载 rs:", s["preRs"])

    # 让它自然播完 → 应该无缝接到下一批第一条
    p.evaluate("""() => { const v = document.querySelector('#play video');
        if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration - 1.2);
            const pr = v.play(); if (pr && pr.catch) pr.catch(() => {}); } }""")
    t0 = time.time()
    hit = None
    while time.time() - t0 < 15:
        s = snap(p)
        if s["batch"] != 0 or (s["aid"] and s["aid"] != snap(p)["aid"]):
            pass
        if s["batch"] and s["batchQ"] and s["aid"] == s["firstOfNext"]:
            hit = s
            break
        p.wait_for_timeout(200)
    if hit:
        print("② 播完自动接下一批：", json.dumps({k: hit[k] for k in ("aid", "batch", "batchQ", "rs",
                                                                "paused", "where", "stat")}, ensure_ascii=False))
        print("   网格批次条跟着走:", hit["batch"] == 1, "| 接上时 readyState:", hit["rs"],
              "| 立刻在播:", hit["paused"] is False)
    else:
        print("② 没跨批！", json.dumps(snap(p), ensure_ascii=False))

    # ③ 手动箭头跨批（往回：应该跳到上一批的最后一条）
    s = snap(p)
    prev_target = s["firstOfPrev"]
    p.keyboard.press("ArrowLeft")
    p.wait_for_timeout(2500)
    s2 = snap(p)
    print("③ 手动上一条跨批：", json.dumps({k: s2[k] for k in ("aid", "batch", "batchQ", "where")}, ensure_ascii=False),
          "| 到上一批最后一条:", s2["aid"] == prev_target, "| 命中:", s2["aid"] == prev_target)

    # ④ 搜索时不跨批
    p.keyboard.press("Escape")
    if p.evaluate("() => document.getElementById('play').classList.contains('on')"):
        p.keyboard.press("Escape")
    p.fill("#search", "a")
    p.wait_for_timeout(800)
    p.evaluate("""() => { const d = document.querySelector('.card'); if (d) d.querySelector('.shot img').click(); }""")
    p.wait_for_timeout(2500)
    s = snap(p)
    print("④ 搜索态：", json.dumps({k: s[k] for k in ("aid", "idx", "inBatch", "nextDis")}, ensure_ascii=False),
          "| 末条时 nextForPlay 空:", s["idx"] == s["inBatch"] - 1 and s["want"] is None)

    print("页面 JS 异常：", errs)
    b.close()
