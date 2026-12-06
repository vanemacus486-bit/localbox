"""原型行为冒烟测试：状态机 / 键盘 / 拖动 / 变体切换。"""
import pathlib
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent
URL = (ROOT / "play-overlay.html").as_uri()
ok, bad = [], []


def ck(name, cond, extra=""):
    (ok if cond else bad).append(f"{name} {extra}".strip())


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1200, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(URL)
    pg.wait_for_timeout(300)

    ck("默认方向 A", pg.evaluate("document.documentElement.dataset.variant") == "A")
    ck("默认在播（暂停图标）", pg.evaluate("document.querySelector('.LA .a-play').classList.contains('is-playing')"))

    pg.keyboard.press(" ")
    ck("空格暂停", not pg.evaluate("document.querySelector('.LA .a-play').classList.contains('is-playing')"))
    ck("暂停后画面 is-paused", pg.evaluate("document.querySelector('.LA .media').classList.contains('is-paused')"))

    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(120)
    ck("→ 换到第 2 条", pg.evaluate("document.querySelector('.LA [data-bind=\"idx\"]').textContent") == "2")
    ck("标题跟着换", pg.evaluate("document.querySelector('.LA h1').textContent") == "海边的傍晚")

    pg.keyboard.press("ArrowLeft")
    pg.wait_for_timeout(120)
    ck("← 回到第 1 条", pg.evaluate("document.querySelector('.LA [data-bind=\"idx\"]').textContent") == "1")

    # 播完模式
    pg.click('.LA [data-act="mode"][data-mode="loop"]')
    ck("点『循环』高亮", pg.evaluate("document.querySelector('.LA [data-mode=loop]').classList.contains('on')"))
    ck("提示文案跟着换", "单条" in pg.evaluate("document.querySelector('.LA [data-bind=\"modehint\"]').textContent"))
    pg.keyboard.press("l")
    ck("L 键切到漫游", pg.evaluate("document.querySelector('.LA [data-mode=roam]').classList.contains('on')"))
    pg.keyboard.press("l")
    ck("再按 L 回到顺序", pg.evaluate("document.querySelector('.LA [data-mode=seq]').classList.contains('on')"))

    # 拖动进度
    box = pg.locator(".LA [data-act=seek]").bounding_box()
    pg.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] / 2)
    pg.mouse.down()
    pg.mouse.move(box["x"] + box["width"] * 0.8, box["y"] + box["height"] / 2)
    pg.mouse.up()
    t = pg.evaluate("S.t")
    ck("拖进度到 ~80%", 6.5 <= t <= 8.0, f"t={t:.2f}")

    # 音量 / 静音
    pg.keyboard.press("m")
    ck("M 静音 → 按钮 is-muted", pg.evaluate("document.querySelector('.LA [data-act=mute]').classList.contains('is-muted')"))
    pg.keyboard.press("m")
    pg.keyboard.press("ArrowDown")
    ck("↓ 降音量", pg.evaluate("S.vol") == 95, str(pg.evaluate("S.vol")))

    # 复制
    pg.click(".LA [data-act=copy]")
    pg.wait_for_timeout(120)
    ck("复制按钮有反馈", "已复制" in pg.evaluate("document.querySelector('.LA [data-act=copy]').textContent"))

    # 关闭 / 重开
    pg.keyboard.press("Escape")
    ck("Esc 关闭浮层", pg.evaluate("document.body.classList.contains('closed')"))
    pg.wait_for_timeout(320)
    ck("幕布可点", pg.evaluate("getComputedStyle(document.getElementById('reopen')).opacity") == "1")
    pg.click("#reopen button")
    ck("重开回来", not pg.evaluate("document.body.classList.contains('closed')"))

    # 变体切换
    pg.keyboard.press("2")
    pg.wait_for_timeout(120)
    ck("数字键 2 → B", pg.evaluate("document.documentElement.dataset.variant") == "B")
    ck("B 层可见", pg.evaluate("getComputedStyle(document.querySelector('.LB')).display") != "none")
    ck("A 层隐藏", pg.evaluate("getComputedStyle(document.querySelector('.LA')).display") == "none")

    # B：闲置隐藏 + 抽屉
    pg.wait_for_timeout(3000)
    ck("B 闲置后控制层收起", pg.evaluate("document.getElementById('bStage').classList.contains('idle')"))
    pg.mouse.move(600, 400)
    pg.wait_for_timeout(200)
    ck("动鼠标回来", not pg.evaluate("document.getElementById('bStage').classList.contains('idle')"))
    pg.click('.LB [data-act="drawer"]')
    ck("详情抽屉打开", pg.evaluate("document.getElementById('bDrawer').classList.contains('open')"))
    ck("抽屉里同步标题", pg.evaluate("document.querySelector('.b-db h2').textContent") == "海边的傍晚")

    # D：sheet 展开
    pg.keyboard.press("4")
    pg.wait_for_timeout(120)
    pg.click(".LD .d-morebtn")
    pg.wait_for_timeout(400)
    ck("D 抽屉展开", pg.evaluate("document.querySelector('.d-more').classList.contains('open')"))
    ck("chevron 翻转", pg.evaluate("document.getElementById('dSheet').classList.contains('expanded')"))
    pg.click(".LD .d-morebtn")
    pg.wait_for_timeout(400)
    ck("再点收起", not pg.evaluate("document.querySelector('.d-more').classList.contains('open')"))

    # C：队列条点下一条
    pg.keyboard.press("3")
    pg.wait_for_timeout(120)
    before = pg.evaluate("S.i")
    pg.click(".LC [data-act=next]")
    ck("C 右栏『下一条』能换条", pg.evaluate("S.i") != before)
    ck("C 左栏没有任何组件", pg.evaluate("document.querySelectorAll('.LC .c-main > *:not(.media)').length") == 0)

    ck("无 JS 异常", not errs, str(errs[:2]))
    b.close()

print(f"PASS {len(ok)}")
for s in ok:
    print("  ✓", s)
if bad:
    print(f"FAIL {len(bad)}")
    for s in bad:
        print("  ✗", s)
