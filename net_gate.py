"""代理闸门：本机代理挂了就让抖音直连，别让整条 Bridge 更新跟着挂。

2026-10-25 18:02 的真实现场：
  * Clash Party（mihomo.exe，127.0.0.1:7890）当时不在（进程 18:03:58 才起来），
  * Edge（Playwright，走系统 WinINET 代理 127.0.0.1:7890）
      -> Page.goto: net::ERR_PROXY_CONNECTION_FAILED at https://www.douyin.com/
  * douyin_fav_http.py（curl_cffi 默认 trust_env，读 HTTP_PROXY/https_proxy）
      -> curl: (7) Failed to connect to www.douyin.com:443 over proxy 127.0.0.1
      -> 异常没被 TemplateExpired 兜住，直接冒成 Traceback -> update.ps1 失败。
抖音直连是通的（实测：直连 HEAD https://www.douyin.com/ 返回 404 = 已经连上，
不走代理也一样），所以这里的策略很简单：**探到代理连不上，抖音相关请求一律直连**。

三个出口给三种栈用：
  * curl_proxies()      -> curl_cffi（proxies=...）
  * requests_proxies()  -> requests（proxies=...，注意 trust_env 会再读环境变量）
  * playwright_proxy()  -> Edge/Chromium（launch 的 proxy=...，覆盖系统代理）
"""
from __future__ import annotations

import os
import socket
import time
import urllib.parse

_PROBE_TIMEOUT = 0.6          # 秒；本机回环，连不上就是真没起
_CACHE_SECONDS = 3.0          # 一次更新里会问很多次，别每次都做 TCP 握手
_cache: dict[str, object] = {"ts": 0.0, "state": None}
_LAST_NOTE = ""


# ------------------------------------------------------------------ 读配置


def _registry_proxy() -> tuple[str, int] | None:
    """系统（WinINET）代理 —— Edge/Chromium 默认就走它，跟环境变量无关。"""
    try:
        import winreg
    except Exception:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
            if not int(enabled):
                return None
            server, _ = winreg.QueryValueEx(k, "ProxyServer")
    except Exception:
        return None
    if not server:
        return None
    # 可能是 "http=127.0.0.1:7890;https=..." 这种串
    for part in str(server).split(";"):
        part = part.split("=", 1)[-1].strip()
        hp = urllib.parse.urlsplit(part if "//" in part else "http://" + part)
        if hp.hostname:
            try:
                return hp.hostname, int(hp.port or 80)
            except ValueError:
                return None
    return None


def _env_proxy() -> tuple[str, int] | None:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        raw = os.environ.get(name)
        if not raw:
            continue
        hp = urllib.parse.urlsplit(raw if "//" in raw else "http://" + raw)
        if hp.hostname:
            try:
                return hp.hostname, int(hp.port or 80)
            except ValueError:
                continue
    return None


def _tcp_alive(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def state() -> dict:
    """{'dead': bool, 'why': str} —— dead=True 表示“有代理配置但连不上”。"""
    now = time.time()
    cached = _cache.get("state")
    if cached is not None and now - float(_cache["ts"]) < _CACHE_SECONDS:
        return cached  # type: ignore[return-value]

    notes = []
    dead = False
    for label, probe in (("env", _env_proxy), ("system", _registry_proxy)):
        addr = probe()
        if not addr:
            continue
        host, port = addr
        if _tcp_alive(host, port):
            notes.append(f"{label} {host}:{port} OK")
        else:
            dead = True
            notes.append(f"{label} {host}:{port} 连不上")
    st = {"dead": dead, "why": "；".join(notes) or "没有代理配置"}
    _cache["ts"] = now
    _cache["state"] = st
    return st


def proxy_dead() -> bool:
    return bool(state()["dead"])


def reset_cache() -> None:
    _cache["ts"] = 0.0
    _cache["state"] = None


def note() -> str:
    """给日志用的一行说明；只在状态变化时返回非空（避免每次请求都刷屏）。"""
    global _LAST_NOTE
    st = state()
    line = ("代理不可用 -> 抖音直连（" if st["dead"] else "代理可用（") + st["why"] + "）"
    if st["dead"] and _LAST_NOTE != line:
        _LAST_NOTE = line
        return line
    return ""


# ------------------------------------------------------------------ 三个出口


def curl_proxies() -> dict:
    """curl_cffi 的 proxies 参数。空串 = 明确不用代理（libcurl 语义）。"""
    return {"all": ""} if proxy_dead() else {}


def requests_proxies() -> dict:
    """requests 的 proxies 参数。"""
    return {"http": "", "https": ""} if proxy_dead() else {}


def playwright_proxy() -> dict | None:
    """Playwright launch 的 proxy 参数；直接写 direct:// 覆盖系统代理。"""
    return {"server": "direct://"} if proxy_dead() else None


if __name__ == "__main__":
    st = state()
    print(("代理不可用 -> 抖音直连（" if st["dead"] else "代理可用（") + st["why"] + "）")
