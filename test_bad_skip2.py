# -*- coding: utf-8 -*-
"""坏文件跳过 —— 带完整状态轨迹的验收（v2）。

时序（这次对了）：
  1) 页面加载后**先**把「第二条」的直链 monkeypatch 成必然 404 的地址；
  2) 再点第一条 → 预载阶段就该发现第二条坏了 → 标记 + 改预载第三条；
  3) 第一条播完 → 跳过第二条、直接播第三条（且第三条是预载好的）；
  4) 全程记录 (aid, 可见性, readyState, 状态行) 轨迹，确认坏画面一次都没露。

前提：解析服务在跑。用法：venv\\Scripts\\python.exe test_bad_skip2.py
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import click_card, first_video_run

PAGE = (Path(__file__).resolve().parent / "douyin_data" / "Bridge.html").as_uri()
BAD = "https://v11-weba.douyinvod.com/broken-not-exist/video.mp4"

PATCH = """(target) => {
    if (!window.__realResolve) window.__realResolve = resolveUrl;
    const real = window.__realResolve;
    resolveUrl = (id) => real(id).then(j => (id === target)
        ? Object.assign({}, j, {url: '%s'}) : j);
    return true;
}""" % BAD

SNAP = """() => {
    const v = document.querySelector('#play video');
    const pre = document.querySelector('#prebox video');
    const list = visible();
    return {aid: v ? v.dataset.aid : null, vis: v ? (v.style.visibility || 'visible') : null,
            rs: v ? v.readyState : null, paused: v ? v.paused : null,
            pre: pre ? pre.dataset.aid : null, preRs: pre ? pre.readyState : null,
            bad: [...badIds], skipRun: skipRun, preFails: preFails,
            stat: document.getElementById('plstat').textContent};
}"""

with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs, reqs = [], []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.on("response", lambda r: reqs.append((r.status, r.url[:60])) if "broken-not-exist" in r.url else None)
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    ids = p.evaluate("() => visible().map(d => d.aweme_id)")
    # 2026-10-11：库里混着图文/图集/实况（它们不是视频、没有 <video>），必须挑**连续三条真视频**
    # 才谈得上「第一条播完跳过坏的第二条接第三条」。见 bridge_test_util.py 的注释。
    run = first_video_run(ids, need=3)
    if len(run) < 3:
        raise SystemExit("当前批次前 14 条里挑不到连续 3 条视频，换个批次再跑")
    item1, item2, item3 = run
    print("抽到的连续三条视频:", [x[-6:] for x in run])

    p.evaluate(PATCH, item2)                     # ① 先把第二条弄坏
    print("① 已把第二条({})的直链指向坏地址".format(item2[-6:]))

    assert click_card(p, item1), "点不到第一条的卡片"

    # ② 预载阶段应当发现坏文件
    t0, hit = time.time(), None
    while time.time() - t0 < 25:
        s = p.evaluate(SNAP)
        if item2 in s["bad"]:
            hit = s
            break
        p.wait_for_timeout(200)
    print("② 预载期发现坏文件:", bool(hit),
          json.dumps(hit, ensure_ascii=False) if hit else "")
    if hit:
        print("   标记了第二条:", item2 in hit["bad"], "| 改预载第三条:", hit["pre"] == item3,
              "| preFails:", hit["preFails"])

    # ③ 播完第一条 → 跳过第二条 → 播第三条；同时记录整条轨迹
    p.evaluate("() => { const v=document.querySelector('#play video'); "
               "if (v && isFinite(v.duration)) { v.currentTime = Math.max(0, v.duration-1.2); "
               "const pr=v.play(); if (pr&&pr.catch) pr.catch(()=>{}); } }")
    log = []
    t0 = time.time()
    while time.time() - t0 < 25:
        s = p.evaluate(SNAP)
        tag = (s["aid"], s["vis"], s["rs"], bool(s["paused"]))
        if not log or log[-1][0] != tag:
            log.append((tag, round(time.time() - t0, 1), s["stat"]))
        if s["aid"] == item3 and s["paused"] is False and s["rs"] >= 2:
            break
        p.wait_for_timeout(100)
    print("③ 过渡轨迹（aid 后 6 位 / 可见性 / readyState / 暂停 / 时刻 / 状态行）:")
    for (tag, t, st) in log:
        print("    {:<8} {:<8} rs={:<3} pause={:<5} {:>5}s  {}".format(
            (tag[0] or '-')[-6:], str(tag[1]), ('-' if tag[2] is None else tag[2]),
            str(tag[3]), t, (st or '')[:40]))
    leaked = [t for (t, _, _) in [(tag, t, st) for (tag, t, st) in log]
              if t[0] == item2 and t[1] != 'hidden']
    print("   坏画面以可见状态出现过:", len(leaked), "次（应为 0）")
    s = p.evaluate(SNAP)
    print("   最终: aid={} rs={} 在播={} | 坏条目={} | 状态: {}".format(
        (s["aid"] or '-')[-6:], s["rs"], s["paused"] is False, [x[-6:] for x in s["bad"]], s["stat"]))
    print("   落在第三条:", s["aid"] == item3, "| 第二条被标记:", item2 in s["bad"])
    print("   坏地址请求:", reqs[:3] if reqs else "（浏览器没为坏地址发请求？）")

    print("页面 JS 异常：", errs)
    b.close()
