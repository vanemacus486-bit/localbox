# -*- coding: utf-8 -*-
"""用本机 Edge（Playwright channel=msedge）打开 Bridge.html，检查：
控制台报错、渲染出的卡片数、列数持久化。

用法：
  python check_bridge_render.py            # 只体检
  python check_bridge_render.py --cols 6   # 点 6 列 -> 刷新 -> 看是否记住
"""
import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
HTML = HERE / "douyin_data" / "Bridge.html"
PROFILE = HERE / ".browser-profile-colstest"

SNAP = """() => ({
  cards: document.querySelectorAll('#grid .card').length,
  cardsDirect: document.querySelectorAll('#grid > *').length,
  gridEmpty: (document.getElementById('grid')||{}).innerHTML === '',
  cols: document.body.dataset.cols || '(none)',
  ls: localStorage.getItem('bridge.cols'),
  tab: document.body.dataset.tab,
  dataFav: (typeof DATA !== 'undefined' && DATA.fav ? DATA.fav.length : -1),
  dataLike: (typeof DATA !== 'undefined' && DATA.like ? DATA.like.length : -1)
})"""


def run(set_cols=None):
    errs = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="msedge", headless=True,
            viewport={"width": 1600, "height": 1000},
            args=["--allow-file-access-from-files"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # net:: 是环境问题（解析服务没起 / 断网），记下来但不判红
        page.on("console", lambda m: errs.append(
            ("(net) " if "net::" in m.text else "") + "%s: %s" % (m.type, m.text[:300]))
            if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append("pageerror: %s" % str(e)[:300]))
        page.goto(HTML.as_uri(), wait_until="load")
        page.wait_for_timeout(3000)
        print("初始:", json.dumps(page.evaluate(SNAP), ensure_ascii=False))

        if set_cols:
            page.evaluate("""(n) => {
                const b = document.querySelector('#colseg button[data-cols="'+n+'"]');
                if (b) b.click();
            }""", str(set_cols))
            page.wait_for_timeout(400)
            print("点击 %s 后:" % set_cols, json.dumps(page.evaluate(SNAP), ensure_ascii=False))
            page.reload(wait_until="load")
            page.wait_for_timeout(3000)
            print("刷新后:", json.dumps(page.evaluate(SNAP), ensure_ascii=False))

        ctx.close()

    print("--- 控制台 error ---")
    print("(无)" if not errs else "\n".join(errs[:20]))
    hard = [e for e in errs if not e.startswith("(net)")]
    soft = [e for e in errs if e.startswith("(net)")]
    if soft:
        print("  （%d 条 net:: 属环境问题，解析服务没起就会出现，不判红）" % len(soft))
    print("判定：%s" % ("红：%d 条真错误" % len(hard) if hard else "绿"))
    return 0 if not hard else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cols", default=None)
    sys.exit(run(ap.parse_args().cols))
