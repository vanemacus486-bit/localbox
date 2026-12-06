# -*- coding: utf-8 -*-
"""验收：坏文件（放不出来的）静默跳过 —— 不卡住、不露坏画面、预载阶段就换掉。

做法：把「下一条」的直链 monkeypatch 成一个必然 404 的地址（模拟文件被破坏），
看页面是不是：① 预载阶段就发现并改预载再下一条 ② 真播到它时立刻跳过、坏画面从不显示。

前提：解析服务在跑。用法：venv\\Scripts\\python.exe test_bad_skip.py
"""
import json
import os
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
BAD = "https://v11-weba.douyinvod.com/broken-not-exist/video.mp4"

PATCH = """(target) => {
    if (!window.__realResolve) window.__realResolve = resolveUrl;
    const real = window.__realResolve;
    resolveUrl = (id) => real(id).then(j => (id === target)
        ? Object.assign({}, j, {url: '%s'}) : j);
    return target;
}""" % BAD

UNPATCH = "() => { if (window.__realResolve) { resolveUrl = window.__realResolve; window.__realResolve = null; } return true; }"


def snap(p):
    return p.evaluate("""() => {
        const v = document.querySelector('#play video');
        const pre = document.querySelector('#prebox video');
        const list = visible();
        return {aid: v ? v.dataset.aid : null, vis: v ? (v.style.visibility || 'visible') : null,
                rs: v ? v.readyState : null, paused: v ? v.paused : null,
                idx: list.findIndex(d => v && d.aweme_id === v.dataset.aid),
                ids: list.map(d => d.aweme_id), n: list.length,
                pre: pre ? pre.dataset.aid : null, preRs: pre ? pre.readyState : null,
                bad: [...badIds], skipRun: skipRun, preFails: preFails,
                stat: document.getElementById('plstat').textContent};
    }""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    ids = p.evaluate("() => visible().map(d => d.aweme_id)")
    item1, item2, item3 = ids[0], ids[1], ids[2]
    print("列表前三条:", ids[:3])

    # ① 正常打开第一条，并把「下一条」指成坏地址
    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    p.wait_for_timeout(2500)
    shown = []
    print("① 开播:", json.dumps({k: snap(p)[k] for k in ("aid", "rs", "paused", "pre", "vis")}, ensure_ascii=False))
    p.evaluate(PATCH, item2)          # 把第二条的直链弄坏

    # ② 预载阶段应该发现坏文件 → 标记 + 改预载第三条
    t0, hit = time.time(), None
    while time.time() - t0 < 25:
        s = snap(p)
        if item2 in s["bad"]:
            hit = s
            break
        p.wait_for_timeout(250)
    print("② 预载期发现坏文件:", bool(hit), json.dumps({k: hit[k] for k in ("bad", "pre", "preRs", "preFails", "stat")},
                                                  ensure_ascii=False) if hit else "")
    if hit:
        print("   已标记坏条目:", item2 in hit["bad"], "| 改预载的是第三条:", hit["pre"] == item3)

    # ③ 播完第一条：应该直接跳到第三条（第二条被跳过），全程看不到坏画面
    p.evaluate("() => { const v=document.querySelector('#play video'); "
               "if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration-1.2); "
               "const pr=v.play(); if (pr&&pr.catch) pr.catch(()=>{}); } }")
    seen = []
    t0, played = time.time(), None
    while time.time() - t0 < 20:
        s = snap(p)
        seen.append((s["aid"], s["vis"], s["rs"]))
        if s["aid"] == item3 and s["paused"] is False:
            played = s
            break
        p.wait_for_timeout(120)
    print("③ 自动跳到可播的那条:", bool(played),
          json.dumps({k: played[k] for k in ("aid", "rs", "paused", "stat")}, ensure_ascii=False) if played else "")
    leaked = [(a, v, r) for (a, v, r) in seen if a == item2 and v != 'hidden']
    print("   坏画面泄漏次数（应为 0）:", len(leaked), leaked[:3])
    print("   跳过的坏条目:", snap(p)["bad"])

    # ④ 手动去点那条坏的：也应该立刻跳过，不显示
    p.evaluate(UNPATCH)
    p.keyboard.press("Escape")
    p.wait_for_timeout(500)
    # 直接播坏 id（相当于用户点了那张卡）
    p.evaluate("""(bad) => { IDX[tab][bad] = IDX[tab][bad] || IDX[tab][visible()[0].aweme_id];
        openPlay(bad); }""", item2)
    t0, s = time.time(), None
    while time.time() - t0 < 15:
        s = snap(p)
        if s["aid"] and s["aid"] != item2 and s["paused"] is False:
            break
        p.wait_for_timeout(200)
    print("④ 手动点坏条目 → 已跳到:", s["aid"], "| 是哪条:", s["aid"] == item3 or s["aid"] == item1,
          "| 状态:", s["stat"])

    # ⑤ 恢复正常（不 patch）后：一切照旧
    p.evaluate(UNPATCH)
    p.keyboard.press("Escape")
    p.reload(timeout=120000)
    p.wait_for_timeout(4000)
    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    p.mouse.click(xy["x"], xy["y"])
    p.wait_for_timeout(3500)
    s = snap(p)
    print("⑤ 回归：", json.dumps({k: s[k] for k in ("aid", "rs", "paused", "pre", "stat", "bad")}, ensure_ascii=False))
    print("   没有误判坏条目:", s["bad"] == [] or s["bad"] is None)

    print("页面 JS 异常：", errs)
    b.close()
