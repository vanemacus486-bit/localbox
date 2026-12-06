# -*- coding: utf-8 -*-
"""验收：「全量重扫」按钮 + 第二个确认框 + 进度态（不会真去爬，只看 UI 与状态机）。

用法：venv\\Scripts\\python.exe test_full_button.py
"""
import json
import os

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = "file:///" + (HERE + "/douyin_data/Bridge.html").replace("\\", "/")
SHOT = os.path.join(HERE, "shots")


def st(p):
    return p.evaluate("""() => ({
        hasBtn: !!document.getElementById('updfull'),
        btnText: (document.getElementById('updfull') || {}).textContent,
        btnTitle: (document.getElementById('updfull') || {}).title,
        m2on: document.getElementById('modal2').classList.contains('on'),
        m1on: document.getElementById('modal').classList.contains('on'),
        m2text: document.getElementById('modal2').innerText.replace(/\\s+/g, ' ').slice(0, 260),
        updDisabled: document.getElementById('upd').disabled,
        fullDisabled: document.getElementById('updfull').disabled,
        boxOn: document.getElementById('updbox').classList.contains('on'),
        lbl: document.getElementById('updlbl').textContent,
        updRunning: updRunning, updFull: updFull,
        proto: PROTOCOL, protoFull: PROTOCOL_FULL
    })""")


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="msedge", headless=False, args=["--no-first-run"])
    p = b.new_context(viewport={"width": 1536, "height": 864}).new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)[:200]))
    p.goto(PAGE, timeout=120000)
    p.wait_for_timeout(3500)
    s = st(p)
    print("① 按钮存在:", s["hasBtn"], "| 文案:", s["btnText"], "| title:", s["btnTitle"][:60])
    print("   协议:", s["proto"], "/", s["protoFull"])

    p.click("#updfull")
    p.wait_for_timeout(600)
    s = st(p)
    print("② 点「全量重扫」：modal2 开:", s["m2on"], "| 增量框没被打开:", s["m1on"] is False)
    print("   文案:", s["m2text"])
    p.screenshot(path=os.path.join(SHOT, "97-modal2.png"))

    # Esc 关掉（确认框开着时快捷键守卫要拦住播放层等）
    p.keyboard.press("Escape")
    p.wait_for_timeout(400)
    print("③ Esc 关闭:", st(p)["m2on"] is False)

    # 真点「开始全量重扫」：按钮该双双禁用 + 进度条出现 + 标签是「全量」
    p.click("#updfull")
    p.wait_for_timeout(300)
    p.click("#f2go")
    p.wait_for_timeout(900)
    s = st(p)
    print("④ 开始全量：", json.dumps({k: s[k] for k in ("m2on", "updDisabled", "fullDisabled",
                                                   "boxOn", "lbl", "updRunning", "updFull")},
                                 ensure_ascii=False))
    print("   两个按钮都禁:", s["updDisabled"] and s["fullDisabled"], "| 进度条出现:", s["boxOn"],
          "| 状态是全量:", s["updFull"] is True)
    p.screenshot(path=os.path.join(SHOT, "98-full-running.png"))

    # 让进度标签走一次「全量 · xxx」（伪造进度图不现实，直接验证前缀逻辑用的变量）
    print("⑤ 标签前缀用的变量 updFull =", s["updFull"], "（lookProgress 会拼成「全量 · 正在抓取收藏…」）")

    print("页面 JS 异常：", errs)
    b.close()
