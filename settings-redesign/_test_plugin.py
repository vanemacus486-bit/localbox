"""端到端验证插件产物：把 preview.html 里的重构 CSS/装饰脚本剥掉，
改成走 plugin/dsh-settings-pro/client.js（真实插件入口 + 假 ModuleLoader）。
"""
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE / "shots"
OUT.mkdir(exist_ok=True)
CLIENT = HERE / "plugin" / "dsh-settings-pro" / "client.js"

html = (HERE / "preview.html").read_text(encoding="utf-8")
# 去掉直接引入的重构样式与装饰脚本，只留「原始面板 + 主题令牌」
html = html.replace('<link rel="stylesheet" href="./core/dsp.css" />\n', "")
html = re.sub(r'\s*<script src="\./core/dsp-decorate\.js"></script>\n', "\n", html)
# 让相对路径指向 build/
test_html = HERE / "_test_plugin.html"
test_html.write_text(html, encoding="utf-8")

LOADER_SHIM = """
window.__ModuleLoader__ = {
  load(def) {
    const module = { exports: {} };
    const factory = def.factory((name) => {
      throw new Error("unexpected require: " + name);
    });
    window.__loaded = { id: def.id, exports: factory };
    if (factory && typeof factory.apply === "function") factory.apply({});
  },
};
"""


def run() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--force-color-profile=srgb"])
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        problems = []
        page.on("pageerror", lambda err: problems.append(f"pageerror: {err}"))
        page.on(
            "console",
            lambda msg: problems.append(f"console {msg.type}: {msg.text}") if msg.type == "error" else None,
        )

        for theme in ("light", "dark"):
            page.goto(f"{test_html.as_uri()}?theme={theme}")
            page.add_init_script(LOADER_SHIM)
            page.reload()
            page.wait_for_timeout(300)
            page.add_script_tag(path=str(CLIENT))
            page.wait_for_timeout(500)

            state = page.evaluate(
                """() => {
                    const panel = document.querySelector('[role="dialog"]');
                    const head = panel && panel.querySelector('.dsp-head');
                    const groups = [...document.querySelectorAll('.dsp-group')].map(
                      (n) => n.textContent.trim() + '@' + n.style.order);
                    const cells = [...document.querySelectorAll('[class*="_navCell"]')].map(
                      (n) => n.textContent.trim() + '@' + (n.style.order || '-'));
                    return {
                      loaded: window.__loaded ? window.__loaded.id : null,
                      styleTags: document.querySelectorAll('style[data-plugin-css="dsh-settings-pro/panel.css"]').length,
                      hasHead: !!head,
                      hasSearch: !!document.querySelector('.dsp-search input'),
                      closeLabelVisible: (() => {
                        const label = document.querySelector('[class*="_hiddenLabel"]');
                        if (!label) return 'no-label';
                        const rect = label.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                      })(),
                      hasKbd: !!document.querySelector('.dsp-kbd'),
                      card: !!document.querySelector('.dsp-card-body'),
                      cardTitle: (document.querySelector('.dsp-card-title') || {}).textContent || null,
                      foot: (document.querySelector('.dsp-card-foot') || {}).textContent || null,
                      panelWidth: panel ? Math.round(panel.getBoundingClientRect().width) : 0,
                      groups,
                      cells,
                    };
                }"""
            )
            print(theme, state)
            page.screenshot(path=str(OUT / f"plugin-{theme}.png"))

            # 搜索 + 展开 + 切分区
            page.fill(".dsp-search input", "模型")
            page.wait_for_timeout(200)
            visible = page.evaluate(
                """() => [...document.querySelectorAll('[class*="_navCell"]')]
                     .filter((n) => n.getAttribute('data-dsp-hidden') === '0')
                     .map((n) => n.textContent.trim())"""
            )
            print("  search 模型 ->", visible)
            page.fill(".dsp-search input", "")
            page.click(".dsp-expand")
            page.wait_for_timeout(400)
            wide = page.evaluate(
                """() => Math.round(document.querySelector('[role="dialog"]').getBoundingClientRect().width)"""
            )
            print("  wide width:", wide)
            page.click(".dsp-expand")
            page.wait_for_timeout(300)
            page.click("text=内置插件")
            page.wait_for_timeout(400)
            card_title = page.evaluate(
                """() => (document.querySelector('.dsp-card-title') || {}).textContent || null"""
            )
            print("  after switch, card title:", card_title)
            page.screenshot(path=str(OUT / f"plugin-{theme}-switch.png"))

            # 关掉再打开：面板被移除后重新挂载，装饰层应重新接管
            reattach = page.evaluate(
                """async () => {
                    const overlay = document.querySelector('.AnXs9G_overlay');
                    const clone = overlay.cloneNode(true);
                    overlay.remove();
                    await new Promise((r) => setTimeout(r, 60));
                    const fresh = clone.cloneNode(true);
                    fresh.querySelector('.dsp-head')?.remove();
                    fresh.querySelector('[role="dialog"]').removeAttribute('data-dsp');
                    document.body.appendChild(fresh);
                    await new Promise((r) => setTimeout(r, 200));
                    const panel = document.querySelector('[role="dialog"]');
                    return {
                      hasHead: !!panel.querySelector('.dsp-head'),
                      heads: panel.querySelectorAll('.dsp-head').length,
                      cards: panel.querySelectorAll('.dsp-card').length,
                      groups: panel.querySelectorAll('.dsp-group').length,
                    };
                }"""
            )
            print("  reopen:", reattach)

        print("problems:", problems or "none")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(run())
