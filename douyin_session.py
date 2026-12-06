"""抖音浏览器会话（Playwright + 系统 Edge 持久化 profile）。

这个模块没有随 backup 仓库一起备份过（`.browser-profile/` 被 .gitignore 排除，
`douyin_session.py` 本身则从未提交），但 Bridge 的 26 个脚本都依赖它，接口如下：

    from douyin_session import DouyinSession, FAVORITE_URL, LIKE_URL, PROFILE

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("开始前检查")
        s.page.goto(FAVORITE_URL, wait_until="domcontentloaded")
        cookies = s._ctx.cookies("https://www.douyin.com")

约定（按调用方实际用法反推）：
  * `DouyinSession(...)` 是 context manager，`__exit__` 负责关浏览器。
  * `s.page`    -> Playwright Page（调用方用到 goto / on / evaluate / locator / ...）
  * `s._ctx`    -> Playwright BrowserContext（调用方用来 .cookies(...)）
  * `s.assert_logged_in(msg)` -> 未登录时抛 RuntimeError，消息里带 `NOT_LOGGED_IN`
    （update.ps1 靠这个子串判定会话失效）
  * `PROFILE`   -> 持久化 profile 目录（Path）
  * `FAVORITE_URL` / `LIKE_URL` -> 收藏 / 喜欢 页面地址

命令行：
    python douyin_session.py login    # 开窗口，扫码登录后按 Enter 关闭
    python douyin_session.py verify   # 只验证登录态；未登录打印 NOT_LOGGED_IN 并退出码 1
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import net_gate          # 代理闸门：本机代理没起时时直连（否则 Edge 报 ERR_PROXY_CONNECTION_FAILED）

HERE = Path(__file__).parent

# 持久化 profile：Playwright + 系统 Edge 的真实会话（cookie / localStorage 都在这里）
from bridge_paths import PROFILE

FAVORITE_URL = "https://www.douyin.com/user/self?showTab=collection"
LIKE_URL = "https://www.douyin.com/user/self?showTab=like"

# 判定"已登录"的 cookie 名。抖音的登录态主要靠这些：
#   sessionid / sessionid_ss  —— 主会话
#   sid_tt / uid_tt           —— 账号标识
#   passport_csrf_token       —— 表单 token（登录后才有）
LOGIN_COOKIES = ("sessionid", "sessionid_ss", "sid_tt")

# 有些页面在未登录时仍会渲染，靠这些 DOM 标记辅助判断
LOGIN_BTN_SELECTORS = [
    'button:has-text("登录")',
    '[data-e2e="login-button"]',
    '#login-panel-new',
]

DEFAULT_TIMEOUT = 45000  # ms，与 douyin_like.py 里的取值一致


class DouyinSession:
    """打开一个持久化的 Edge 窗口，复用它已有的抖音登录态。"""

    def __init__(self, headless: bool = False, profile: Path | str | None = None,
                 timeout: int = DEFAULT_TIMEOUT, force_direct: bool = False):
        self.headless = headless
        self.profile = Path(profile) if profile else PROFILE
        self.timeout = timeout
        self.force_direct = force_direct   # True = 不管系统代理，一律直连（代理热身失败后重试用）
        self._pw = None
        self._pw_cm = None
        self._ctx = None
        self.page = None

    # ---------------------------------------------------------------- 生命周期

    def __enter__(self) -> "DouyinSession":
        self.profile.mkdir(parents=True, exist_ok=True)
        self._pw_cm = sync_playwright()
        self._pw = self._pw_cm.__enter__()
        # Edge/Chromium 默认吃系统代理（WinINET 127.0.0.1:7890）。Clash 重启的空档里
        # 那是死端口，页面直接 net::ERR_PROXY_CONNECTION_FAILED；探到没起就写 direct://
        # 覆盖掉系统代理 —— 抖音直连可达（2026-10-25 实测）。
        proxy = {"server": "direct://"} if self.force_direct else net_gate.playwright_proxy()
        if proxy:
            why = "强制直连" if self.force_direct else net_gate.note()
            print(f">>> {why}（浏览器不走系统代理）", flush=True)
        launch_kw = {}
        if proxy:
            launch_kw["proxy"] = proxy
        self._ctx = self._pw.chromium.launch_persistent_context(
            str(self.profile),
            channel="msedge",              # 用系统装的 Edge，不下载 Chromium
            headless=self.headless,
            viewport={"width": 1280, "height": 900},
            locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled", "--mute-audio"],
            ignore_default_args=["--enable-automation"],
            **launch_kw,
        )
        # launch_persistent_context 自带一个空白页，复用它而不是再开一个
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self.page.set_default_timeout(self.timeout)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False

    def close(self) -> None:
        try:
            if self._ctx is not None:
                self._ctx.close()
        except Exception:
            pass
        finally:
            self._ctx = None
            self.page = None
            if self._pw_cm is not None:
                try:
                    self._pw_cm.__exit__(None, None, None)
                except Exception:
                    pass
                self._pw_cm = None
                self._pw = None

    # ---------------------------------------------------------------- 登录态

    def cookie_map(self) -> dict:
        if self._ctx is None:
            return {}
        return {c["name"]: c["value"] for c in self._ctx.cookies("https://www.douyin.com")}

    def is_logged_in(self) -> bool:
        cookies = self.cookie_map()
        return any(len(cookies.get(name, "")) > 10 for name in LOGIN_COOKIES)

    def assert_logged_in(self, where: str = "") -> None:
        tag = f"{where}：" if where else ""
        if self.is_logged_in():
            return
        raise RuntimeError(
            f"{tag}NOT_LOGGED_IN 抖音会话已失效。先扫码登录一次：\n"
            f"    {sys.executable} {Path(__file__).name} login"
        )

    def login(self, wait_seconds: int | None = None) -> bool:
        """打开抖音，等用户扫码，直到检测到登录 cookie。"""
        print(">>> 正在打开抖音登录页（用系统 Edge）…", flush=True)
        self.page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        print(">>> 请在弹出的窗口里扫码 / 登录抖音。", flush=True)
        print(">>> 登录成功后会自动继续（也可按 Ctrl+C 中止）。", flush=True)

        deadline = None if wait_seconds is None else time.time() + wait_seconds
        while True:
            if self.is_logged_in():
                print(">>> 已检测到登录 cookie，会话已保存到", self.profile, flush=True)
                return True
            if deadline is not None and time.time() > deadline:
                print(">>> NOT_LOGGED_IN 等待超时，仍未登录。", flush=True)
                return False
            time.sleep(2)


# -------------------------------------------------------------------- CLI


def _cmd_login() -> int:
    with DouyinSession(headless=False) as s:
        ok = s.login()
    return 0 if ok else 1


def _cmd_verify() -> int:
    with DouyinSession(headless=True) as s:
        # 先访问一次抖音，让 cookie 有机会被带出来（headless 下也能读持久化 cookie）
        try:
            s.page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=20000)
        except Exception as e:
            print(f">>> 打开抖音失败（网络？）：{e}", flush=True)
        if s.is_logged_in():
            print(">>> LOGGED_IN 抖音会话有效。", flush=True)
            return 0
        print(">>> NOT_LOGGED_IN 抖音会话已失效。先扫码登录一次：", flush=True)
        print(f"    {sys.executable} {Path(__file__).name} login", flush=True)
        return 1


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "verify"
    if cmd == "login":
        return _cmd_login()
    if cmd == "verify":
        return _cmd_verify()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
