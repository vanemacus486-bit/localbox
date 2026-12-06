"""端到端验证：起一个隔离 profile 的真实 DSH Web（含 dsh-settings-pro），
用 Playwright 打开设置面板，验证重构是否真的生效，并出浅色/深色两张实机图。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE / "shots"
OUT.mkdir(exist_ok=True)

NODE = os.path.join(Path.home(), ".dsh", "dsh-runtimes", "dsh-primary-runtime", "dependencies", "node", "bin", "node.exe")
# 可用环境变量 DSH_CLI 覆盖（各机器的 DSH 安装位置不同）
CLI = os.environ.get("DSH_CLI", os.path.join(Path.home(), "AppData", "Local", "Programs", "DeepSeek Harness", "resources", "app", "dsh", "node_modules", "@deepseek-ai", "dsh", "lib", "bin.js"))
PROFILE = "zz-verify"
HOME = Path.home() / ".dsh"
PROFILE_DIR = HOME / "profiles" / PROFILE

PROFILE_PACKAGE = """{
  "name": "dsh-profile-zz-verify",
  "private": true,
  "dependencies": {
    "dsh-settings-pro": "file:../../plugins/dsh-settings-pro"
  },
  "dsh": {
    "profile": {
      "bundles": [
        "@deepseek-ai/dsh-base",
        "@deepseek-ai/dsh-web-app"
      ]
    }
  }
}
"""

PROFILE_PATCH = """- insert:
    - id: ui-settings-pro
      name: dsh-settings-pro
"""


def ensure_profile() -> None:
    """建验证 profile。
    DSH_VERIFY_MODE=minimal（默认）：只装本插件的干净 profile；
    DSH_VERIFY_MODE=desktop：原样复制 desktop profile 的配置，用来核对真实导航分区列表。
    """
    mode = os.environ.get("DSH_VERIFY_MODE", "minimal")
    global PROFILE, PROFILE_DIR
    if mode == "desktop":
        PROFILE = "zz-verify-desktop"
        PROFILE_DIR = HOME / "profiles" / PROFILE
        src = HOME / "profiles" / "desktop"
        if PROFILE_DIR.exists():
            shutil.rmtree(PROFILE_DIR, ignore_errors=True)
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        for name in ("package.json", "cordis.patch.yml", "cordis.yml"):
            shutil.copy2(src / name, PROFILE_DIR / name)
        # 踢掉两个只对桌面端有意义的插件：它们会抢端口、拉隧道，验证用不上
        pkg = json.loads((PROFILE_DIR / "package.json").read_text(encoding="utf-8"))
        bundles = pkg["dsh"]["profile"]["bundles"]
        pkg["dsh"]["profile"]["bundles"] = [
            b for b in bundles if b not in ("dsh-pocket", "ds-harness-remote", "dsh-purge")
        ]
        (PROFILE_DIR / "package.json").write_text(
            json.dumps(pkg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # dsh-purge 首次安装会弹「用户须知」遮罩，挡着设置面板；验证里把它摘掉
        patch_path = PROFILE_DIR / "cordis.patch.yml"
        lines = patch_path.read_text(encoding="utf-8").splitlines(keepends=True)
        kept, index = [], 0
        while index < len(lines):
            if lines[index].lstrip().startswith("- insert:"):
                block = [lines[index]]
                cursor = index + 1
                while cursor < len(lines) and (lines[cursor].startswith(" ") or not lines[cursor].strip()):
                    block.append(lines[cursor])
                    cursor += 1
                if any("dsh-purge" in item for item in block):
                    print("[host] stripped dsh-purge insert block")
                else:
                    kept.extend(block)
                index = cursor
                continue
            kept.append(lines[index])
            index += 1
        patch_path.write_text("".join(kept), encoding="utf-8")
        print("[host] copied desktop profile config ->", PROFILE_DIR)
    elif PROFILE_DIR.exists() and (PROFILE_DIR / "package.json").exists():
        return
    else:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        (PROFILE_DIR / "package.json").write_text(PROFILE_PACKAGE, encoding="utf-8")
        (PROFILE_DIR / "cordis.patch.yml").write_text(PROFILE_PATCH, encoding="utf-8")
        (PROFILE_DIR / "cordis.yml").write_text("[]\n", encoding="utf-8")
        print("[host] created profile", PROFILE_DIR)
    link = PROFILE_DIR / "node_modules"
    if not link.exists():
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(HOME / "profiles" / "desktop" / "node_modules")],
            check=True,
            capture_output=True,
        )


def boot():
    proc = subprocess.Popen(
        [NODE, CLI, "--profile", PROFILE, "--no-open", "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    deadline = time.time() + 90
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                raise SystemExit("host exited: " + str(proc.returncode))
            continue
        print("[host]", line.rstrip())
        m = re.search(r"(http://127\.0\.0\.1:\d+/\?token=\S+)", line)
        if m:
            return proc, m.group(1)
        if line.lower().lstrip().startswith("error"):
            raise SystemExit("host error: " + line)
    raise SystemExit("host did not print a URL in time")


def main() -> int:
    ensure_profile()
    proc, url = boot()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", args=["--force-color-profile=srgb"])
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            problems = []
            page.on("pageerror", lambda err: problems.append(f"pageerror: {err}"))
            page.on(
                "console",
                lambda msg: problems.append(f"console {msg.type}: {msg.text}")
                if msg.type == "error"
                else None,
            )

            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(6000)
            page.screenshot(path=str(OUT / "live-boot.png"))
            print("boot shot ok")

            def dialogs():
                return page.evaluate(
                    """() => [...document.querySelectorAll('[role="dialog"]')].map((n) => {
                        const r = n.getBoundingClientRect();
                        return {
                          cls: n.className.slice(0, 80),
                          size: [Math.round(r.width), Math.round(r.height)],
                          text: (n.textContent || '').replace(/\\s+/g, ' ').slice(0, 90),
                        };
                    })"""
                )

            print("dialogs at boot:", json.dumps(dialogs(), ensure_ascii=False))

            # 关掉 onboarding / 欢迎弹窗
            for _ in range(3):
                clicked = page.evaluate(
                    """() => {
                        const wanted = ['开始使用', '跳过', '稍后', '知道了', '继续', '关闭', '稍后再说'];
                        const btns = [...document.querySelectorAll('[role="dialog"] button')];
                        for (const b of btns) {
                          const label = (b.textContent || '').trim();
                          if (wanted.some((w) => label.includes(w))) { b.click(); return label; }
                        }
                        return null;
                    }"""
                )
                page.wait_for_timeout(500)
                if not clicked:
                    break
                print("dismissed:", clicked)
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # 打开设置：先快捷键，再退回点侧栏「设置」
            def settings_panel():
                return page.evaluate_handle(
                    """() => {
                        for (const node of document.querySelectorAll('[role="dialog"]')) {
                          if (node.querySelector('[class*="_navList"]')) return node;
                        }
                        return null;
                    }"""
                ).as_element()

            page.keyboard.press("Control+Alt+,")
            page.wait_for_timeout(900)
            panel = settings_panel()
            if not panel:
                try:
                    page.get_by_text("设置", exact=True).first.click(timeout=4000)
                except Exception as exc:  # noqa: BLE001
                    print("click 设置 failed:", exc)
                page.wait_for_timeout(900)
                panel = settings_panel()
            print("settings panel found:", bool(panel))
            print("dialogs now:", json.dumps(dialogs(), ensure_ascii=False))
            if not panel:
                print("problems:", problems or "none")
                browser.close()
                return 1

            state = page.evaluate(
                """() => {
                    const panel = [...document.querySelectorAll('[role="dialog"]')].find(n => n.querySelector('[class*="_navList"]'));
                    if (!panel) return { error: 'no panel' };
                    const rect = panel.getBoundingClientRect();
                    const cells = [...panel.querySelectorAll('[class*="_navCell"]')].map(
                      (n) => (n.textContent || '').trim());
                    return {
                      styleTags: document.querySelectorAll('style[data-plugin-css="dsh-settings-pro/panel.css"]').length,
                      hasHead: !!panel.querySelector('.dsp-head'),
                      hasSearch: !!panel.querySelector('.dsp-search input'),
                      hasExpand: !!panel.querySelector('.dsp-expand'),
                      hasKbd: !!panel.querySelector('.dsp-kbd'),
                      cardTitle: (panel.querySelector('.dsp-card-title') || {}).textContent || null,
                      cardDesc: (panel.querySelector('.dsp-card-desc') || {}).textContent || null,
                      foot: (panel.querySelector('.dsp-card-foot') || {}).textContent || null,
                      groups: [...panel.querySelectorAll('.dsp-group')].map((n) => n.textContent.trim()),
                      cells,
                      width: Math.round(rect.width),
                      height: Math.round(rect.height),
                      display: getComputedStyle(panel).display,
                      gridAreas: getComputedStyle(panel).gridTemplateAreas,
                    };
                }"""
            )
            print("state:", json.dumps(state, ensure_ascii=False))

            page.screenshot(path=str(OUT / "live-light.png"))

            # 真·主题切换：通用设置页里的「外观」就是主题开关
            page.click('[role="dialog"] [class*="_navCell"]:has-text("通用设置")')
            page.wait_for_timeout(800)
            page.screenshot(path=str(OUT / "live-general.png"))
            try:
                page.click('[role="dialog"] button:has-text("深色")', timeout=4000)
                page.wait_for_timeout(800)
                print("dark attr:", page.evaluate("() => document.body.hasAttribute('data-ds-dark-theme')"))
                page.screenshot(path=str(OUT / "live-dark.png"))
                page.click('[role="dialog"] button:has-text("浅色")', timeout=4000)
                page.wait_for_timeout(800)
                print("light attr:", page.evaluate("() => document.body.hasAttribute('data-ds-dark-theme')"))
            except Exception as exc:  # noqa: BLE001
                print("theme switch via UI failed:", exc)
                page.evaluate("() => document.body.setAttribute('data-ds-dark-theme','')")
                page.wait_for_timeout(400)
                page.screenshot(path=str(OUT / "live-dark.png"))
                page.evaluate("() => document.body.removeAttribute('data-ds-dark-theme')")

            # 回到账号页，确认「卡中卡」已消除
            try:
                page.click('[role="dialog"] [class*="_navCell"]:has-text("账号")')
                page.wait_for_timeout(800)
                flat = page.evaluate(
                    """() => {
                        const card = document.querySelector('.dsp-card');
                        return card ? { flat: card.classList.contains('dsp-flat'),
                                        bg: getComputedStyle(card).backgroundColor,
                                        border: getComputedStyle(card).borderTopWidth } : null;
                    }"""
                )
                print("account card:", flat)
                dump = page.evaluate(
                    """() => {
                        const body = document.querySelector('.dsp-card-body');
                        const root = body && body.firstElementChild;
                        if (!root) return null;
                        return [...root.children].slice(0, 6).map((n) => {
                          const s = getComputedStyle(n);
                          return {
                            cls: (n.className || '').slice(0, 40),
                            border: s.borderTopWidth + ' ' + s.borderTopStyle + ' ' + s.borderTopColor,
                            radius: s.borderTopLeftRadius,
                            bg: s.backgroundColor,
                            shadow: s.boxShadow.slice(0, 40),
                          };
                        });
                    }"""
                )
                print("account children:", json.dumps(dump, ensure_ascii=False))
                page.screenshot(path=str(OUT / "live-account-flat.png"))
            except Exception as exc:  # noqa: BLE001
                print("account check skipped:", exc)

            # 搜索
            page.fill(".dsp-search input", "模型")
            page.wait_for_timeout(400)
            hits = page.evaluate(
                """() => [...document.querySelectorAll('[role="dialog"] [class*="_navCell"]')]
                     .filter((n) => n.getAttribute('data-dsp-hidden') === '0')
                     .map((n) => (n.textContent || '').trim())"""
            )
            print("search 模型 ->", hits)
            page.fill(".dsp-search input", "")

            # 展开
            page.click(".dsp-expand")
            page.wait_for_timeout(500)
            wide = page.evaluate(
                """() => { const r = [...document.querySelectorAll('[role="dialog"]')].find(n => n.querySelector('[class*="_navList"]')).getBoundingClientRect();
                     return [Math.round(r.width), Math.round(r.height)]; }"""
            )
            print("wide size:", wide)
            page.screenshot(path=str(OUT / "live-wide.png"))
            page.click(".dsp-expand")
            page.wait_for_timeout(400)

            # 切分区：点第二个导航项
            labels = page.evaluate(
                """() => [...document.querySelectorAll('[role="dialog"] [class*="_navCell"]')].map(
                   (n) => (n.textContent || '').trim())"""
            )
            print("nav labels:", labels)
            if len(labels) > 1:
                page.click(f'[role="dialog"] [class*="_navCell"]:has-text("{labels[1]}")')
                page.wait_for_timeout(900)
                after = page.evaluate(
                    """() => ({
                         title: (document.querySelector('.dsp-card-title') || {}).textContent || null,
                         cards: document.querySelectorAll('.dsp-card').length,
                         heads: document.querySelectorAll('.dsp-head').length,
                       })"""
                )
                print("after switch:", after)
                page.screenshot(path=str(OUT / "live-switch.png"))

            print("problems:", problems or "none")
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())




