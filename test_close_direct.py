# -*- coding: utf-8 -*-
"""小验收：直链模式关掉（Esc / ✕ / 点遮罩）后 <video> 必须被拆掉（不留后台声音）+ 截图。

用法：venv\\Scripts\\python.exe test_close_direct.py
"""
import os

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
SHOT = os.path.join(HERE, "shots")


def state(p):
    return p.evaluate("""() => ({videos: document.querySelectorAll('#play video').length,
        iframes: document.querySelectorAll('#play iframe').length,
        on: document.getElementById('play').classList.contains('on'),
        stat: document.getElementById('plstat').textContent})""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:160]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)

    for how in ("Esc", "✕", "遮罩"):
        xy = p.eval_on_selector(".card .shot img", "el => {const r = el.getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2};}")
        p.mouse.click(xy["x"], xy["y"])
        p.wait_for_timeout(3500)
        opened = state(p)
        if how == "Esc":
            p.keyboard.press("Escape")
        elif how == "✕":
            p.click("#plclose")
        else:
            p.mouse.click(8, 430)
        p.wait_for_timeout(800)
        print("{} 关闭 → 开着时 {} / 关掉后 {}".format(how, opened, state(p)))
        if how == "Esc":
            p.screenshot(path=os.path.join(SHOT, "92-direct-close.png"))
    print("页面 JS 异常:", errs)
    b.close()
