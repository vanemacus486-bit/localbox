# -*- coding: utf-8 -*-
"""测试公用小工具（2026-10-11 新增）。

为什么需要它：Bridge 库从 2026-10-11 起把**图文 / 图集 / 实况**按各自的形态渲染（它们不是视频，
根本没有 <video>）。老测试里「取前三条可见条目当视频测」的前提因此不成立了 —— 拿图文帖做视频
断言会误报失败。这里统一提供「从当前可见列表里挑出真视频（kind=video）」的取法。
前提：解析服务在跑（127.0.0.1:9021）。
"""
import json
import time
import urllib.request

RESOLVER = "http://127.0.0.1:9021"


def launch(pw, headless=True, args=None):
    """起浏览器：优先本机 Edge（channel=msedge）。

    Playwright 自带的 chromium 在这台机器上没装（只有系统 Edge），
    裸 pw.chromium.launch() 会报 "Executable doesn't exist"，
    所以所有测试统一从这里起。
    """
    a = list(args or ["--no-first-run"])
    try:
        return pw.chromium.launch(channel="msedge", headless=headless, args=a)
    except Exception:
        return pw.chromium.launch(headless=headless, args=a)

def resolve(aid, timeout=30):
    try:
        from bridge_private import capability
        request = urllib.request.Request("%s/resolve?aweme_id=%s" % (RESOLVER, aid),
                                         headers={"X-Bridge-Token": capability()})
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return json.load(r)
    except Exception:
        return {}


def kind(aid):
    return resolve(aid).get("kind") or resolve(aid).get("err")


def is_video(aid):
    return resolve(aid).get("kind") == "video"


def first_video_run(ids, need=3, scan=14):
    """可见列表里**连续** need 条都是真视频的那一段（保持「这一条的下一条就是下一条」的语义）。"""
    seg = []
    for aid in list(ids)[:scan]:
        if is_video(aid):
            seg.append(aid)
            if len(seg) >= need:
                return seg
        else:
            seg = []
    return []


def click_card(p, aid, wait=0):
    """真鼠标点某张卡片的封面（找不到就返回 False，让调用方决定怎么办）。"""
    el = p.query_selector('.card[data-id="%s"] .shot img' % aid)
    if not el:
        return False
    el.scroll_into_view_if_needed()
    el.click()
    if wait:
        time.sleep(wait)
    return True
