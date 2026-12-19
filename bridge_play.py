# -*- coding: utf-8 -*-
"""单条抖音视频的**直链解析**（复用 douyin_signer + 已有的 cookie 模板）。

为什么需要它：官方 iframe 播放器在浏览器里不能自动播（跨域 iframe 的自动播放策略，
实测 mute/muted/volume/isAutoPlay 参数一概无效）；而**我们自己的 <video>** 播直链，
在用户点过页面之后是允许带声音自动播的 —— 这就是「点一下就播」的关键。
顺带好处：无水印、无抖音 UI、键盘不被 iframe 抢走。

两用：
  * `play_resolve.py`（本地小服务）import 这里的 resolve()
  * 命令行自检：venv\\Scripts\\python.exe bridge_play.py <aweme_id> [gear]
"""
import json
from collections import OrderedDict
from copy import deepcopy
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
import math

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "douyin_signer"))

import bridge_ledger
from bridge_private import template_path
TEMPLATE = template_path(root=HERE)
from bridge_paths import DATA
RECYCLE = DATA / "recycle.json"   # 回收站账本（脚本写、页面只读）
CACHE_TTL = 1500          # 直链自带 x-expires（小时级）；本地再缓存 25 分钟，省得每点一条都打接口

CACHE_CAPACITY = 256
_cache = OrderedDict()
_cache_lock = threading.Lock()


def _cache_get(key, now):
    with _cache_lock:
        for expired in [k for k, v in _cache.items() if v[0] <= now]:
            del _cache[expired]
        if key not in _cache:
            return None
        _cache.move_to_end(key)
        return deepcopy(_cache[key][1])


def _link_ttl(value, wall_now=None):
    """Honor the earliest known signature deadline, with a 30s safety margin.

    Walk returned media URLs, including album images/live/music. Unknown signing
    schemes keep the existing TTL; malformed known deadlines are never cached.
    """
    wall_now = time.time() if wall_now is None else wall_now
    ttl = float(CACHE_TTL)
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, str) and item.startswith(('https://', 'http://')):
            try:
                for name, raw in parse_qsl(urlsplit(item).query, max_num_fields=256):
                    if name.lower() not in ('x-expires', 'expires', 'expire'):
                        continue
                    deadline = float(raw)
                    if not math.isfinite(deadline):
                        return 0.0
                    ttl = min(ttl, deadline - wall_now - 30)
            except ValueError:
                return 0.0
    return max(0.0, ttl)


def _cache_put(key, value):
    now = time.monotonic()
    ttl = _link_ttl(value)
    # Expose the same deadline to metadata-only frontend lookahead.
    value['cache_expires_at'] = time.time() + ttl
    with _cache_lock:
        for expired in [k for k, v in _cache.items() if v[0] <= now]:
            del _cache[expired]
        _cache.pop(key, None)
        if ttl > 0:
            _cache[key] = (now + ttl, deepcopy(value))
            _cache.move_to_end(key)
        while len(_cache) > CACHE_CAPACITY:
            _cache.popitem(last=False)


def invalidate(aid, gear=1080):
    """Discard the previous signature before a fresh attempt, even if it fails."""
    with _cache_lock:
        _cache.pop((str(aid), int(gear)), None)
_recycle_lock = threading.Lock()   # 解析服务是 ThreadingHTTPServer，预载会并发打进来


def record_gone(aid, reason="", msg="", src="play"):
    """把「这条已经放不出来」记进回收站账本（`douyin_data/recycle.json`）。

    为什么记在这里：**页面一个文件都不写**（用户的硬契约），所以持久化只能由脚本/服务做 ——
    解析服务正好是那个唯一知道「抖音说这条没了」的进程，顺手记一笔，零额外请求。

    只存 id + 原因 + 时间：文案/作者/封面都还在 favorites.json / likes.json 里，
    重建时按 id 摘出来就够了，不重复存。**回收时间取第一次发现**，重复调用不覆盖。
    原子写（tmp + os.replace）+ 锁串行。
    """
    aid = str(aid or "")
    if not aid:
        return False
    with bridge_ledger.lock_for(RECYCLE), _recycle_lock:
        try:
            cur = json.loads(RECYCLE.read_text(encoding="utf-8")) if RECYCLE.exists() else {}
        except Exception:
            cur = {}
        if not isinstance(cur, dict):
            cur = {}
        if aid in cur:                     # 已经记过：只补原因，时间不动
            if reason and not (cur[aid] or {}).get("reason"):
                cur[aid]["reason"] = reason
                _recycle_write(cur)
            return False
        now = time.time()
        cur[aid] = {"at": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
                    "ts": int(now), "reason": reason or "",
                    "msg": (msg or "")[:120], "src": src}
        return _recycle_write(cur)


def _recycle_write(cur):
    try:
        RECYCLE.parent.mkdir(parents=True, exist_ok=True)
        tmp = RECYCLE.with_name("recycle.tmp.json")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, RECYCLE)
        return True
    except Exception:
        return False

# 镜像选择：跨域的 file:// 页面**发不出 Referer**，而实测 v26-web 那条不带 Referer 一律 403
# （浏览器里表现成 err=4「no supported sources」），v11-weba 各档都 206。所以按 host 排个序。
_MIRROR_RANK = (("v11-weba.douyinvod.com", 3), ("www.douyin.com", 2))


def _pick_url(urls):
    """在同一个 codec 的多个镜像里挑一条**裸请求就能播**的（按 host 偏好排序）。"""
    best, rank = "", -1
    for u in urls:
        host = (urlsplit(u).hostname or "") if u else ""
        r = 1
        for pat, sc in _MIRROR_RANK:
            if host.startswith(pat):
                r = sc
                break
        if r > rank:
            best, rank = u, r
    return best


def _rank(urls):
    """按 host 偏好从高到低排序（给探针按序试）。"""
    def score(u):
        host = (urlsplit(u).hostname or "") if u else ""
        for pat, sc in _MIRROR_RANK:
            if host.startswith(pat):
                return sc
        return 1
    return sorted([u for u in urls if u], key=score, reverse=True)


_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def probe_url(url, timeout=8, kinds=("video", "octet-stream")):
    """真去拿前 1KB，看这条链能不能出字节。

    2026-10-10 用户要求「文件坏了就直接跳过、别卡住、甚至不要显示」—— 这一层是**提前**
    把「文件已经被破坏/已删/镜像 403」的挡掉，页面那边还有一层（确认能播才显示）。
    用 stream=True + 只读 1KB：万一 CDN 忽略 Range（返回 200 全量），也不会把整部视频拉下来。

    `kinds` 是允许的 content-type 子串。**视频不再接受 audio/**：图文帖的外层 video 是空壳，
    它的 play_addr 指向配乐 mp3，音频地址过去会被当成「能播」而漏过三层坏文件防线 ——
    实测就是它在页面上播出「有声无画」的空框（见 2026-10-11 的图文帖排查）。
    """
    from utils import http_client as requests
    try:
        from bridge_security import open_media
        r = open_media(requests.get, url,
                       headers={"range": "bytes=0-1023", "user-agent": _UA}, timeout=timeout)
        code = r.status_code
        ct = (r.headers.get("content-type") or "").lower()
        try:
            chunk = next(r.iter_content(1024), b"")
        finally:
            try:
                r.close()
            except Exception:
                pass
        if code not in (200, 206):
            return False
        return bool(chunk) and any(k in ct for k in kinds)
    except Exception as error:
        from bridge_security import raise_tls_failure
        raise_tls_failure(error)
        return False


def pick_playable(urls, timeout=8, kinds=("video", "octet-stream")):
    """镜像里第一条**真能出字节**的；一个都不行就返回空串（调用方自己决定兜底/跳过）。"""
    for u in _rank(urls):
        if probe_url(u, timeout=timeout, kinds=kinds):
            return u
    return ""


class ResolveError(RuntimeError):
    """kind: cookie（登录态挂了）| net（限流/网络）| gone（已删/私密）| unavailable（暂不可用）

    `reason` 是抖音自己的 filter_reason（实测见过 `status_self_see` = 仅自己可见/已删），
    回收站靠它区分「作者删了」还是「设成私密了」。
    """

    def __init__(self, kind, msg, reason=""):
        super().__init__(msg)
        self.reason = reason if isinstance(reason, str) else ""
        # 空详情、缺地址和审核中均可能恢复，不能据此写入回收站。
        if kind == "gone" and self.reason not in (
                "status_self_see", "private", "aweme_private",
                "status_delete", "aweme_deleted", "deleted"):
            kind = "unavailable"
        self.kind = kind


def _auth():
    import douyin_like_http as L          # 复用它的 Auth 壳（cookie 串 -> dict + 公共字段）
    tpl = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    return L, L.Auth(tpl["cookie"], webid=L._webid_from_template(tpl))


# 档位名里除了分辨率还可能有别的数字（实测见过 '...2882...' 这种），只认这一套常见分辨率，
# 否则状态行会显示「直链 · 2882p」这种胡话，选档也会被带偏。
_GEAR_H = (144, 180, 240, 270, 360, 480, 540, 576, 720, 1080, 1440, 2160)


def _gear_h(name):
    """'normal_1080_0' -> 1080；认不出来就 0（0 的档位不参与选档，只是排在最后）。"""
    for part in str(name).split("_"):
        if part.isdigit() and int(part) in _GEAR_H:
            return int(part)
    return 0


def _live_of_image(im):
    """图集里某张图自带的那段视频（实况/动图）。没有就 None。

    2026-10-11 关键发现：实况帖「动」的内容在这里 —— `images[i].video.play_addr` 是一条真 mp4
    （实测 1452x720 / 3.4s，host 与普通视频同一套直链、不需要 Referer）。外层那个 `video`
    是空壳，它的 play_addr 指向配乐 mp3 —— 取错字段就会播成「有声无画」。
    """
    lv = im.get("video") if isinstance(im.get("video"), dict) else None
    if not lv:
        return None
    urls = [u for u in ((lv.get("play_addr") or {}).get("url_list") or []) if u]
    for b in (lv.get("bit_rate") or []):
        urls += [u for u in ((b.get("play_addr") or {}).get("url_list") or []) if u]
    urls = _rank(urls)
    if not urls:
        return None
    return {"url": urls[0], "urls": urls,
            "dur": round((lv.get("duration") or 0) / 1000.0, 1),
            "w": lv.get("width") or 0, "h": lv.get("height") or 0, "probe_ok": False}


def _image_entry(im):
    """图集里的一张图：静态图地址 + （可能是实况的）那段视频。"""
    urls = [u for u in (im.get("url_list") or []) if u]
    if not urls:
        return None
    return {"url": urls[0], "urls": urls, "w": im.get("width") or 0, "h": im.get("height") or 0,
            "live": _live_of_image(im)}


def _probe_images(entries):
    """只探第一张（有实况就探它的那段视频）—— 每张都探等于把图集全下载一遍的开销。"""
    if not entries:
        return False
    e = entries[0]
    if e.get("live"):
        u = pick_playable(e["live"]["urls"])
        e["live"]["probe_ok"] = bool(u)
        if u:
            e["live"]["url"] = u
        return bool(u)
    u = pick_playable(e["urls"], kinds=("image", "octet-stream"))
    if u:
        e["url"] = u
    return bool(u)


# Fixed stripes bound lock memory and serialize fresh attempts with older fetches.
_resolve_locks = [threading.Lock() for _ in range(32)]


def resolve(aid, gear=1080, use_cache=True):
    from bridge_security import aweme_id
    aid = aweme_id(aid)
    gear = int(gear)
    with _resolve_locks[hash((aid, gear)) % len(_resolve_locks)]:
        return _resolve(aid, gear, use_cache)


def _resolve(aid, gear=1080, use_cache=True):
    """返回 {ok, kind, id, url, dur, w, h, gear, gears, desc}；失败抛 ResolveError。

    `kind`：
      * `video` —— 普通视频，`url` 是 ≤gear 的最高档直链
      * `live`  —— 实况/动图（单张图自带一段 mp4），`url` 就是那段 mp4；静态图在 `images[0]`
      * `image` —— 单张静态图，`url` 是图地址
      * `album` —— 多张图的图集，`images[]` 按顺序给（每张可能自带 `live` 那段 mp4）
    """
    from bridge_security import aweme_id
    aid = aweme_id(aid)
    key = (aid, int(gear))
    if not use_cache:
        invalidate(aid, gear)
    cached = _cache_get(key, time.monotonic())
    if use_cache and cached is not None:
        return cached

    L, auth = _auth()
    from builder.header import HeaderBuilder, HeaderType
    from builder.params import Params

    refer = "https://www.douyin.com/video/%s" % aid
    headers = HeaderBuilder.build(HeaderType.GET)
    headers.set_referer(refer)
    headers.with_uifid(auth)
    headers.with_bd_readonly(auth)

    p = Params()
    p.add_param("device_platform", "webapp")
    p.add_param("aid", "6383")
    p.add_param("channel", "channel_pc_web")
    p.add_param("aweme_id", str(aid))
    p.with_platform(round_trip_time="0")
    p.with_web_id(auth=auth, url=refer)
    p.with_uifid(auth)
    p.with_verify_fp(auth)
    p.with_a_bogus()
    url = p.signed_url("https://www.douyin.com/aweme/v1/web/aweme/detail/", auth)

    try:
        j, err = L._fetch(auth, url, headers.get())
    except Exception as e:                       # _fetch 会抛 TemplateExpired 等
        raise ResolveError("cookie", "%s: %s" % (type(e).__name__, str(e)[:140]))
    if j is None:
        raise ResolveError("net", str(err)[:140])

    ad = j.get("aweme_detail") or {}
    v = ad.get("video") or {}
    # 抖音自己说这条为什么没了（`status_self_see` = 仅自己可见 / 已被删）。回收站用它写明原因。
    _fd = j.get("filter_detail") or {}
    _why = _fd.get("filter_reason") or ""
    _wmsg = _fd.get("detail_msg") or ""
    if not v:
        raise ResolveError("gone", _wmsg or "响应里没有 video（可能已删/私密）", _why)

    # ---- 图文/图集/实况：**不是视频**，外层的 video 是空壳（bit_rate 空、duration 0，
    # play_addr 指向配乐 mp3）。三种形态要分开交出去，让页面按形态渲染：
    #   image = 单张静态图 · album = 多张图（要一张张翻）· live = 实况/动图（图自带一段 mp4）
    # 判据里不等同于「duration==0」，只认 images / aweme_type==68 —— 正常视频里也有
    # bit_rate 为空的（4K 竖版那种靠 play_addr 兜底），不能把它们误判成图文。
    imgs = [im for im in (ad.get("images") or []) if isinstance(im, dict)]
    if imgs or ad.get("aweme_type") == 68:
        entries = [e for e in (_image_entry(im) for im in imgs) if e]
        if not entries:
            raise ResolveError("gone", "图文帖但没有可用的图片地址", _why)
        lives = [e for e in entries if e.get("live")]
        if lives and len(entries) == 1:
            kind = "live"
        elif len(entries) > 1:
            kind = "album"                 # 多图（可能每张都是实况，实况信息留在 images[].live）
        else:
            kind = "image"
        probed = _probe_images(entries)
        mu = [u for u in (((ad.get("music") or {}).get("play_url") or {}).get("url_list") or []) if u]
        mus = (ad.get("music") or {})
        out = {"ok": True, "kind": kind, "id": str(aid), "n": len(entries),
               "images": entries,
               "url": entries[0]["url"], "dur": 0.0,
               "w": entries[0]["w"], "h": entries[0]["h"],
               "gear": kind, "probe_ok": probed,
               "music": {"url": mu[0] if mu else "", "dur": round((mus.get("duration") or 0) / 1000.0, 1)},
               "desc": (ad.get("desc") or "")[:60]}
        if kind == "live":
            # 单张实况：把「动」的那段 mp4 也摆到顶层，页面可以直接当视频播
            lv = entries[0]["live"]
            out.update({"url": lv["url"], "urls": lv["urls"], "dur": lv["dur"],
                        "w": lv["w"] or entries[0]["w"], "h": lv["h"] or entries[0]["h"],
                        "gear": "live", "probe_ok": bool(lv.get("probe_ok"))})
        _cache_put(key, out)
        return out

    gears = []
    for b in (v.get("bit_rate") or []):
        urls = [u for u in ((b.get("play_addr") or {}).get("url_list") or []) if u]
        if urls:
            gears.append({"name": b.get("gear_name"), "h": _gear_h(b.get("gear_name")),
                          "rate": b.get("bit_rate"), "url": _pick_url(urls), "urls": urls,
                          "h265": bool(b.get("is_h265"))})

    # 排序时把 **H.265 档整体排到后面**。
    # 2026-10-25 实测：抖音有些视频没有 normal_1080_0，只剩 adapt_*_1 这些 is_h265=1 的档。
    # 旧逻辑只看分辨率，会直接选到 H.265 —— 而 Firefox 系（含 Zen）在 file:// 页面下
    # 对 H.265 支持极差：拿到 206 字节流、<video> 不报 error、但 videoWidth 一直是 0，
    # 表现就是「状态写着 直链·1080p，画面全黑，也不报错」。Chrome/Edge 能解 H.265，
    # 所以这个问题只在 Zen 里出现，用 Edge 测试永远复现不了。
    gears.sort(key=lambda g: (0 if not g["h265"] else 1, -g["h"], -(g["rate"] or 0)))
    _avail = [g for g in gears if g["h"] and g["h"] <= int(gear)] or gears
    # 在同编码里挑；万一只有 H.265 可选，也只能用它（页面那边有 noPic() 兜底会跳过）
    pick = next((g for g in _avail if not g["h265"]), None) or (gears[0] if gears else None)
    pa = [u for u in ((v.get("play_addr") or {}).get("url_list") or []) if u]

    # 挑一条**真能出字节**的镜像（文件已被破坏/已删/镜像 403 在这里就现形）；
    # 探针一个都不通时退回按 host 偏好选的那条 —— 有些 CDN 对 Range 请求不友好，
    # 不能因为探针失败就把能播的视频判死（页面那边还有「确认能播才显示 + 报错跳过」兜底）。
    probed = False
    picked_h265 = False
    pick_urls = []
    if pick:
        play_url, h, gname = pick_playable(pick["urls"]), pick["h"], pick["name"]
        probed = bool(play_url)
        play_url = play_url or pick["url"]
        picked_h265 = pick["h265"]
        pick_urls = pick["urls"]
    elif pa:
        play_url = pick_playable(pa)
        probed = bool(play_url)
        play_url = play_url or _pick_url(pa)
        # 「p」按惯例指**短边**：有的视频 bit_rate 是空的，只能走 play_addr，这时若直接拿
        # height 会显示「2882p」（2160x2882 的 4K 竖版）—— 取短边才是 2160p。
        _w, _h = v.get("width") or 0, v.get("height") or 0
        h, gname = (min(_w, _h) if (_w and _h) else (_h or _w)), "play_addr"
        picked_h265 = bool(v.get("is_h265"))
        pick_urls = pa
    else:
        raise ResolveError("gone", "没有任何播放地址", _why)

    out = {"ok": True, "kind": "video", "id": str(aid), "url": play_url,
           "urls": pick_urls,
           "dur": round((v.get("duration") or 0) / 1000.0, 1),
           "w": v.get("width") or 0, "h": h or (v.get("height") or 0),
           "gear": gname, "probe_ok": probed, "h265": picked_h265,
           "gears": [{"name": g["name"], "rate": g["rate"], "h265": g["h265"]} for g in gears[:6]],
           "desc": (ad.get("desc") or "")[:60]}
    _cache_put(key, out)
    return out


def main():
    aid = sys.argv[1] if len(sys.argv) > 1 else "7119869707020242191"
    gear = int(sys.argv[2]) if len(sys.argv) > 2 else 1080
    t0 = time.time()
    try:
        out = resolve(aid, gear)
    except ResolveError as e:
        print(json.dumps({"ok": False, "err": e.kind, "msg": str(e)}, ensure_ascii=False, indent=1))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print("（{:.2f}s）".format(time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
