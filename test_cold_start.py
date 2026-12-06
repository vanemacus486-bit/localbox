# -*- coding: utf-8 -*-
"""冷启动验收：页面刚打开、解析服务不在时点封面会发生什么（会不会卡住/多久退回官方播放器）。

用法：确认没有用户正在播放并手动停止自己启动的解析服务后，再运行
venv\\Scripts\\python.exe test_cold_start.py。GET /quit 已禁用；测试不得关闭用户服务。
"""
import json
import os
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")


def state(p):
    return p.evaluate("""() => ({video: document.querySelectorAll('#play video').length,
        iframe: document.querySelectorAll('#play iframe').length,
        stat: document.getElementById('plstat').textContent,
        on: document.getElementById('play').classList.contains('on')})""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1310, "height": 860}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:160]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)
    xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
    t0 = time.time()
    p.mouse.click(xy["x"], xy["y"])
    for i in range(50):
        p.wait_for_timeout(500)
        s = state(p)
        if s["video"] or s["iframe"]:
            print("落定：{:.1f}s -> {}".format(time.time() - t0, json.dumps(s, ensure_ascii=False)))
            break
    else:
        print("!! 15 秒还没落定：", json.dumps(state(p), ensure_ascii=False))
    print("页面 JS 异常:", errs)
    b.close()
