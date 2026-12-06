# -*- coding: utf-8 -*-
"""验「设置」弹层（apply_settings_panel.py 的产物）。

验的是**生成产物** Bridge.html（不是模板）：底栏收成一行、#set 三个入口、逗号键、
Esc / 点遮罩 / ✕ 关闭、开着时别的快捷键不响应、无 JS 报错，外加一张截图。
用法：venv\\Scripts\\python.exe test_settings_panel.py
"""
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import launch

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / 'douyin_data' / 'Bridge.html'
OUT = ROOT / '_runs' / 'settings_panel'
OUT.mkdir(parents=True, exist_ok=True)
SHOT = OUT / 'set_panel.png'

fails = []


def ck(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  <- " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


# ---------- 0. 产物里的 script 块必须是合法 JS ----------
html = PAGE.read_text(encoding="utf-8")
m = re.search(r"<script>\n(.*)\n</script>", html, re.S)
ck("产物里有 <script> 块", bool(m))
js_path = OUT / 'bridge_prod_check.js'
js_path.write_text(m.group(1), encoding="utf-8")
print("  ... script 块写到 %s（用 node --check 自查）" % js_path)
ck("checkFresh 里有设置守卫", "if (setBox.classList.contains('on')) return;" in html)
ck("快捷键守卫含 #set", "document.getElementById('set').classList.contains('on')" in html)

with sync_playwright() as pw:
    b = launch(pw, headless=True)
    pg = b.new_page(viewport={"width": 1536, "height": 864})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(PAGE.as_uri())
    pg.wait_for_load_state("load")
    time.sleep(0.8)

    m0 = pg.evaluate("""() => {
      const h = document.querySelector('.hint');
      return {
        kbd: h.querySelectorAll('kbd').length,
        text: h.textContent.replace(/\\s+/g,' ').trim(),
        btn: [...h.querySelectorAll('button')].map(b => b.id),
        setInBody: !!document.querySelector('body > #set'),
        setDisplay: getComputedStyle(document.getElementById('set')).display,
        sidebarBtns: [...document.querySelectorAll('#librarySidebar button')].map(b => b.id),
        sidebarLayout: (() => {
          const rect = id => document.getElementById(id).getBoundingClientRect();
          const u = rect('upd'), full = rect('updfull'), tabs = rect('tabs'), settings = rect('setopen');
          return u.bottom <= full.top && full.bottom <= tabs.top && settings.top >= tabs.bottom;
        })(),
        kbdStyle: getComputedStyle(h.querySelector('kbd')).borderRadius,
      };
    }""")
    # 底栏虽然 display:none，DOM 还在；kbd 数量是「说明是否收全」的守卫
    ck("底栏 DOM 完整（kbd >= 9：K J O X / [ ] 1 2 3 4）", m0["kbd"] >= 9, m0["kbd"])
    ck("底栏文案短", len(m0["text"]) < 90, m0["text"])
    ck("底栏有「设置与说明」按钮", m0["btn"] == ["setopen2"], m0["btn"])
    ck("悬浮侧栏保留设置及两种更新，更新在标签上方、设置在下方",
       all(button in m0["sidebarBtns"] for button in ["setopen", "upd", "updfull"])
       and m0["sidebarLayout"], m0["sidebarBtns"])
    ck("#set 直接在 body 下、初始隐藏", m0["setInBody"] and m0["setDisplay"] == "none",
       (m0["setInBody"], m0["setDisplay"]))

    # 逗号键开、守卫、Esc 关
    pg.keyboard.press(",")
    time.sleep(0.25)
    d1 = pg.evaluate("""() => {
      const s = document.getElementById('set');
      return {
        on: s.classList.contains('on'),
        display: getComputedStyle(s).display,
        secs: s.querySelectorAll('.sec').length,
        rows: s.querySelectorAll('.kv .k').length,
        heads: [...s.querySelectorAll('h3')].map(h => h.textContent),
        focused: document.activeElement.id,
        radius: getComputedStyle(s.querySelector('.sheet')).borderRadius,
        png: s.querySelector('.sheet').getBoundingClientRect().height,
        sh: s.querySelector('.sheet').scrollHeight,
      };
    }""")
    ck("『,』打开设置", d1["on"] and d1["display"] == "flex", d1)
    ck("精简设置只保留显示、已移出和账号内容",
       d1["heads"] == ["外观", "每行视频数", "这一页", "已移出（分类）", "账号"]
       and d1["rows"] == 0, d1["heads"])
    ck("导航仅有显示、维护和账号", pg.locator('#setnav .snavitem').all_text_contents() == ["显示", "维护", "账号"])
    ck("移除的设置页面和分组不再存在", pg.locator('#set .pane[data-pane="browse"], #set .pane[data-pane="play"], #set .pane[data-pane="lib"], #setnav .sgroup').count() == 0)
    pg.click('#setnav [data-pane="misc"]')
    ck("维护仅保留已移出且账本仍可用", pg.locator('#set .pane.on h3').all_text_contents() == ["已移出（分类）"]
       and pg.locator('#excsum').is_visible() and pg.locator('#exclist').count() == 1)
    pg.fill('#setsearch', '账号')
    ck("搜索账号可进入账号设置", pg.locator('#set .pane.on h3').all_text_contents() == ["账号"])
    pg.fill('#setsearch', '播放')
    ck("搜索已删除的设置不再出现入口", pg.locator('#setnav .snavitem:visible').count() == 0 and pg.locator('#setnone').is_visible())
    pg.fill('#setsearch', '')
    pg.click('#setnav [data-pane="display"]')
    ck("面板 16px 圆角（规范只用 8/16）", d1["radius"] == "16px", d1["radius"])
    ck("焦点落在关闭按钮上", d1["focused"] == "setclose", d1["focused"])

    pg.keyboard.press("3")            # 设置开着时别的快捷键不该生效
    time.sleep(0.2)
    ck("开着设置时快捷键被挡住（没切标签）",
       pg.evaluate("document.body.dataset.tab") == "fav")
    pg.keyboard.press("Escape")
    time.sleep(0.2)
    ck("Esc 关闭设置", not pg.evaluate("document.getElementById('set').classList.contains('on')"))
    # 1/2/3/4 = 收藏/分类/喜欢/回收站：要验「切到回收站」得按 4（原来按 3，期望 bin，按错了）
    pg.keyboard.press("4")            # 关掉之后同一个键照常生效 —— 证明守卫只挡「开着时」
    time.sleep(0.4)
    ck("关掉后快捷键恢复（切到回收站）", pg.evaluate("document.body.dataset.tab") == "bin")
    pg.click("#tabs .tab[data-tab='fav']")
    time.sleep(0.4)

    # 顶栏按钮开、点遮罩关
    pg.click("#setopen")
    time.sleep(0.25)
    ck("顶栏「设置」按钮能开", pg.evaluate("document.getElementById('set').classList.contains('on')"))
    pg.mouse.click(12, 12)            # 遮罩（面板外）
    time.sleep(0.25)
    ck("点遮罩关闭", not pg.evaluate("document.getElementById('set').classList.contains('on')"))

    # 顶栏按钮开、✕ 关，顺手截图（底栏 .hint 是 display:none，故意收起的）
    pg.click("#setopen")
    time.sleep(0.3)
    ck("顶栏按钮能开", pg.evaluate("document.getElementById('set').classList.contains('on')"))
    pg.screenshot(path=str(SHOT))
    print("  ... 截图 -> %s" % SHOT)
    pg.click("#setclose")
    time.sleep(0.25)
    ck("✕ 关闭", not pg.evaluate("document.getElementById('set').classList.contains('on')"))

    # 底栏视觉（收成一行后页面底部什么样）
    pg.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    time.sleep(0.4)
    pg.screenshot(path=str(SHOT.with_name("set_footer.png")))

    ck("整段没有 JS 报错", not errs, errs[:2])
    b.close()

print()
print("面板高度 %s / 内容 %s（可滚）" % (round(d1["png"]), d1["sh"]))
print("分节：%s" % " | ".join(d1["heads"]))
print("FAILED: %s" % (fails or "无，全部通过"))
sys.exit(1 if fails else 0)
