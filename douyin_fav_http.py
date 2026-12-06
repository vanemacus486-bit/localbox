"""收藏列表的增量抓取 —— 纯 HTTP（curl_cffi），不滚动浏览器。

实测依据（2026-10-08，scrapling_test.json）：
  * listcollection（收藏）**不校验签名**：去掉 a_bogus 照样 200，body 里改 cursor 也 200
    （B2 用例：垃圾 cursor 返回空列表 + status_code=0，没有 sign error）。
  * 对照：喜欢（aweme/favorite）每页 a_bogus 覆盖参数，改 max_cursor 立刻
    Sign Invalid —— 那边只能浏览器滚动。
所以收藏侧走 HTTP 翻页，比浏览器滚动快一个数量级，且不碰 DOM、不碰风控滚动。

增量语义：收藏列表按收藏时间倒序（新在前），新条目只会出现在顶部。
从 cursor=0 逐页抓，对 favorites.json 里的已知 id 去重，**连续 2 页没有新 id 就停**。
平时一周没几条新收藏 → 1~2 页、2 秒左右。

请求模板（URL + headers + cookie 串）存 douyin_data/fav_http_template.json：
  * 文件不存在 / cookie 过期 → 自动开浏览器 15 秒左右抓一次 listcollection 真实请求
    （只抓请求，不滚动），存盘后继续 HTTP。
  * 模板里的签名参数（a_bogus/msToken/verifyFp）按实测原样留着也能用（测试 B），
    所以不需要每次刷新签名，只要 cookie 活着就行。

用法:
  venv\\Scripts\\python.exe douyin_fav_http.py           # 增量（默认，供 update.ps1 调用）
  venv\\Scripts\\python.exe douyin_fav_http.py --full    # 全量：翻到 has_more=0（也就几页）
  venv\\Scripts\\python.exe douyin_fav_http.py --full --prune
                                                       # 全量 + 按账号当前状态重建（取消收藏的移出本地库）
  venv\\Scripts\\python.exe douyin_fav_http.py --browser # 强制重新抓模板
  venv\\Scripts\\python.exe douyin_fav_http.py --dry     # 只看状态，不碰网络
"""
import argparse
import datetime
import json
import sys
import time
from pathlib import Path

import bridge_progress as prog      # 进度图（页面靠它显示"跑到哪了"）
import net_gate                     # 代理闸门：代理没起时抖音直连

HERE = Path(__file__).parent
from bridge_paths import DATA
from bridge_private import template_path, migrate_templates
TEMPLATE = template_path(root=HERE)
CHECKPOINT = DATA / "fav_http_checkpoint.json"
FAV_JSON = DATA / "favorites.json"
FAV_JSONL = DATA / "favorites.jsonl"

COUNT = 10            # 跟浏览器/实测一致的每页条数（count=10 在测试 C 里验过）
STOP_AFTER = 2        # 增量模式：连续这么多页没有新 id 就认为追上本地库了
MAX_PAGES = 200       # 全量模式的安全上限


class TemplateExpired(RuntimeError):
    """HTTP 打不通（cookie 失效 / 返回拦截壳）—— 需要重新抓模板。"""


# ---------------------------------------------------------------- 工具


def _now_ms():
    return time.time() * 1000


def _ms(v):
    """两种游标统一成毫秒：收藏 cursor = 毫秒*1000（>1e14 就除回去）。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f / 1000.0 if f > 1e14 else f


def _fmt(ms, with_time=True):
    try:
        d = datetime.datetime.fromtimestamp(ms / 1000)
        return d.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
    except Exception:
        return "?"


def _year(ms):
    try:
        return datetime.datetime.fromtimestamp(ms / 1000).year
    except Exception:
        return None


def _aweme(item):
    inner = item.get("aweme_info")
    return inner if isinstance(inner, dict) else item


def known_ids():
    if not FAV_JSON.exists():
        return set()
    try:
        rows = json.loads(FAV_JSON.read_text(encoding="utf-8"))
    except Exception:
        return set()
    return {r.get("aweme_id") for r in rows if r.get("aweme_id")}


def template_age_days():
    global TEMPLATE
    TEMPLATE = template_path(root=HERE)
    if not TEMPLATE.exists():
        return None
    try:
        ts = json.loads(TEMPLATE.read_text(encoding="utf-8")).get("saved_at")
        if not ts:
            return None
        saved = datetime.datetime.fromisoformat(ts)
        return (datetime.datetime.now() - saved).total_seconds() / 86400
    except Exception:
        return None


# ---------------------------------------------------------------- 模板


def load_template():
    global TEMPLATE
    TEMPLATE = template_path(root=HERE)
    if not TEMPLATE.exists():
        return None
    try:
        return json.loads(TEMPLATE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _click_collection_tab(page, timeout=0.5):
    """Try a currently visible collection tab; the caller owns readiness/retry timing."""
    selectors = (
        '[data-e2e="user-tab-collection"]',
        'div[role="tab"]:has-text("收藏")',
        '[data-e2e="user-tab-list"]:has-text("收藏")',
        'li:has-text("收藏")',
        'span:has-text("收藏")',
    )
    deadline = time.monotonic() + timeout
    for selector in selectors:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            loc = page.locator(selector).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=max(1, min(500, int(remaining * 1000))))
                return True
        except Exception:
            continue
    return False


def _persist_template(got):
    DATA.mkdir(exist_ok=True)
    migrate_templates(HERE)
    target = DATA / ".private" / "fav_http_template.json"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")


def grab_template_from_session(session, quiet=False, wait_seconds=30):
    """在已打开的已验证会话里抓一次 listcollection 真实请求，存成 HTTP 模板。

    复用调用方的浏览器上下文（不新开窗口、不重新登录）。后台同步用它避免
    弹出可见窗口，并保证抓模板用的是刚验证过身份的同一账号环境。
    """
    from douyin_session import FAVORITE_URL

    def log(*a):
        if not quiet:
            print(*a, flush=True)

    from urllib.parse import urlsplit
    got = {}

    def on_req(req):
        if got:
            return
        try:
            parsed = urlsplit(req.url)
            trusted = (parsed.scheme == 'https' and parsed.hostname == 'www.douyin.com'
                       and parsed.port in (None, 443) and not parsed.username
                       and not parsed.password
                       and parsed.path == '/aweme/v1/web/aweme/listcollection/'
                       and req.method == 'POST')
            if not trusted:
                return
            got.update(url=req.url, headers=dict(req.headers),
                       post=req.post_data or '', method=req.method)
        except (TypeError, ValueError):
            return

    page = session.page
    deadline = time.monotonic() + wait_seconds
    page.on('request', on_req)
    try:
        log('>>> 抓 HTTP 模板：等待收藏页就绪并捕获官方请求…')
        page.goto(FAVORITE_URL, wait_until='domcontentloaded',
                  timeout=max(1, int(wait_seconds * 1000)))
        next_click = time.monotonic()
        while not got:
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                raise RuntimeError(f'{wait_seconds:g} 秒内未捕获官方收藏请求，页面可能尚未就绪；登录状态保留，可重试同步')
            if now >= next_click:
                _click_collection_tab(page, timeout=min(0.5, remaining))
                next_click = time.monotonic() + 2
            # Playwright's synchronous callbacks are dispatched by its own event
            # loop. time.sleep blocks request delivery and misses hydration.
            if not got:
                page.wait_for_timeout(max(1, min(250, int((deadline - time.monotonic()) * 1000))))
        cookies = session._ctx.cookies('https://www.douyin.com')
        got['cookie'] = '; '.join(f"{c['name']}={c['value']}" for c in cookies)
        got['saved_at'] = datetime.datetime.now().isoformat(timespec='seconds')
        _persist_template(got)
        log(f'>>> 模板已保存（cookie {len(got["cookie"])} 字节）')
        return got
    finally:
        page.remove_listener('request', on_req)


def grab_template(quiet=False):
    """开浏览器抓一次 listcollection 真实请求（不滚动），存成 HTTP 模板。

    供 CLI（douyin_fav_http.py --browser / douyin_like_http.py --browser）使用：
    自己开一个可见窗口，代理失败时强制直连重试。后台同步不要用这个，
    改用 grab_template_from_session 复用已验证的会话（不弹窗、不重新登录）。
    """
    from douyin_session import DouyinSession

    def log(*a):
        if not quiet:
            print(*a, flush=True)

    log(">>> 抓 HTTP 模板：开一次 Edge（不滚动），等第一条 listcollection 请求…")
    last_err = None
    # 第一次按系统代理开；打开失败（代理热身 / ERR_PROXY_CONNECTION_FAILED）就
    # 强制直连再开一次 —— 抖音直连可达，这样代理抽风时模板照样能刷出来。
    for attempt, direct in enumerate((False, True)):
        try:
            with DouyinSession(headless=False, force_direct=direct) as s:
                s.assert_logged_in("抓模板前检查")
                return grab_template_from_session(s, quiet=quiet)
        except Exception as e:
            last_err = e
            if attempt == 0:
                log(f">>> 抓模板失败（{type(e).__name__}：{str(e)[:120]}），改强制直连再试一次…")
    raise RuntimeError(
        f"抓模板失败：{type(last_err).__name__}: {str(last_err)[:200]}") from last_err


# ---------------------------------------------------------------- HTTP


def _post_once(tpl, h, cursor, proxies):
    from curl_cffi import requests as creq
    return creq.post(tpl["url"], headers=h,
                     data=f"count={COUNT}&cursor={cursor}",
                     proxies=proxies,
                     impersonate="chrome", timeout=40)


def http_page(tpl, cursor):
    """翻一页。失败（401 / HTML 拦截壳 / 非 0 status / 网络不通 / 非 JSON）抛 TemplateExpired。

    翻页参数走 body（`count=N&cursor=N`，站点原生姿势）；模板 URL 里那串
    a_bogus/msToken/verifyFp 按测试 C 原样留着也能过，不用刷新签名。

    2026-10-25 补的三条兜底（当天 18:02 就是这些把整条更新带崩的）：
      * 本机代理（Clash/mihomo 127.0.0.1:7890）重启的空档 → curl (7)，
        以前直接冒 Traceback；现在按“模板失效”处理，走重抓模板的既有兜底。
      * 代理端口探着是活的、实际连不上（Clash 刚起来还在热身就会这样）：
        这一页自动**强制直连再试一次**，不再指望探测结果。
      * 风控把 body 换成纯文本 `blocked`（不是 HTML 壳、也不以 < 开头）→
        json.loads 抛 JSONDecodeError；现在同样算模板失效。
    """
    warn = net_gate.note()
    if warn:
        print(">>>", warn, flush=True)

    h = {k: v for k, v in tpl["headers"].items() if k.lower() not in ("content-length", "host")}
    h["cookie"] = tpl["cookie"]
    # URL 原样保留（query 里的 a_bogus/msToken/webid 实测留着都能过，测试 B/C），
    # 翻页参数走 body（`count=N&cursor=N`，站点原生姿势）
    first = net_gate.curl_proxies()
    candidates = [first] if first else [{}, {"all": ""}]      # {} = 按环境变量，{"all": ""} = 强制直连
    r, last_err = None, None
    for i, proxies in enumerate(candidates):
        try:
            r = _post_once(tpl, h, cursor, proxies)
            if i:
                print(">>> 代理连不上，已改直连成功", flush=True)
                net_gate.reset_cache()
            break
        except Exception as e:                  # curl (7)/(28)/解析失败都归这里
            last_err = e
            r = None
    if r is None:
        raise TemplateExpired(
            f"请求没发出去（{type(last_err).__name__}: {str(last_err)[:140]}）") from last_err
    if r.status_code != 200:
        raise TemplateExpired(f"HTTP {r.status_code}（cookie 可能已失效）")
    body = r.text
    if body.lstrip().startswith("<"):
        raise TemplateExpired("返回 HTML 拦截壳（<!DOCTYPE…），cookie 过期或风控")
    try:
        j = json.loads(body)
    except ValueError:
        raise TemplateExpired(f"响应不是 JSON（{body[:40]!r}），风控拦截或 cookie 过期") from None
    if j.get("status_code") not in (0, None):
        raise TemplateExpired(f"status_code={j.get('status_code')}（{str(j)[:120]!r}）")
    return j


def crawl(known, tpl, full=False, quiet=False):
    """翻页抓新条目。返回 (本轮新条目表, 元信息)。"""
    def log(*a):
        if not quiet:
            print(*a, flush=True)

    pages, cursor, stall, n_new_pages = [], "0", 0, 0
    new_ids, seen_this_run = set(), set()
    while len(pages) < MAX_PAGES:
        j = http_page(tpl, cursor)
        lst = j.get("aweme_list") or []
        page_new = 0
        for raw in lst:
            aid = str(_aweme(raw).get("aweme_id") or "")
            if not aid or aid in seen_this_run:
                continue
            seen_this_run.add(aid)
            if aid not in known:
                page_new += 1
                new_ids.add(aid)
        pages.append((cursor, _ms(j.get("cursor")), lst, j.get("has_more")))
        prog.set_stage(prog.STAGE_FAV, len(new_ids))     # 页面进度：本轮已抓到的新条数
        stall = stall + 1 if page_new == 0 else 0
        nxt = str(j.get("cursor") or "")
        if not full and stall >= STOP_AFTER:
            log(f">>> 追上本地库（连续 {stall} 页没有新 id），停")
            break
        if not j.get("has_more") or not nxt or nxt == cursor:
            log(">>> 到底了（has_more=0 / cursor 不再前进）")
            break
        cursor = nxt
        time.sleep(0.4)
    return pages, new_ids


# ---------------------------------------------------------------- 整理


def rows_for(pages, new_ids):
    """新条目 + 收藏时间窗口反推（跟 douyin_snapshot.py 同一套逻辑）。"""
    if not new_ids:
        return []
    now_ms = _now_ms()
    prev_hi = now_ms
    out = []
    for _start_cursor, lo_ms, lst, _more in pages:
        lo = lo_ms
        y_hi, y_lo = _year(prev_hi), _year(lo)
        if lo is None or not (2000 <= (y_lo or 0) <= 2100) or y_lo is None:
            year, confident, win = (y_hi or 0), False, "?"
        else:
            mid = (prev_hi + lo) / 2 if prev_hi > lo else lo
            confident = y_hi == y_lo
            year = y_lo if confident else (_year(mid) or y_lo)
            win = f"{_fmt(lo, False)} ~ {_fmt(prev_hi, False)}"
        for raw in lst:
            it = _aweme(raw)
            aid = str(it.get("aweme_id") or "")
            if aid not in new_ids:
                continue
            author = it.get("author") or {}
            stats = it.get("statistics") or {}
            video = it.get("video") or {}
            out.append({
                "aweme_id": aid,
                "seq": len(out),
                "desc": (it.get("desc") or "").replace("\n", " ").strip(),
                "author": author.get("nickname", ""),
                "author_uid": author.get("uid"),
                "create_time": it.get("create_time"),
                "publish": _fmt((it.get("create_time") or 0) * 1000),
                "duration_ms": video.get("duration"),
                "digg": stats.get("digg_count"),
                "url": f"https://www.douyin.com/video/{aid}",
                "cover": ((video.get("cover") or {}).get("url_list") or [""])[0],
                "collect_year": year,
                "collect_confident": confident,
                "collect_window": win,
            })
        if lo is not None:
            prev_hi = lo
    return out


def merge(rows, old_path):
    """跟 douyin_like.merge 同一个语义：新的在前，老的按 id 去重接在后面。"""
    old = []
    if old_path.exists():
        try:
            old = json.loads(old_path.read_text(encoding="utf-8"))
        except Exception:
            old = []
    have = {r["aweme_id"] for r in rows}
    tail = [r for r in old if r.get("aweme_id") not in have]
    out = rows + tail
    for i, r in enumerate(out):
        r["seq"] = i
    return out, len(rows), len(tail)


def write_lib(out, n_new, n_tail):
    DATA.mkdir(exist_ok=True)
    FAV_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    with FAV_JSONL.open("w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    years = {}
    for r in out:
        years[r["collect_year"]] = years.get(r["collect_year"], 0) + 1
    print(f"=== 收藏库 {len(out)} 条 -> {FAV_JSON.name}（本轮新 {n_new} + 旧保留 {n_tail}）")
    for y in sorted(years):
        print(f"   {y}: {years[y]:5} 条")


def _backup(path, keep=3):
    """覆盖前留证据：favorites.json -> favorites.json.bak-<时间戳>，只留最近的 keep 份。

    跟 douyin_like_http._backup 同一套（全量重建会 clobber 数据文件，备份不是写路径的专利）。
    """
    if not path.exists():
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = path.with_suffix(".json.bak-%s" % stamp)
    try:
        bak.write_bytes(path.read_bytes())
    except Exception:
        return None
    for old in sorted(path.parent.glob(path.name + ".bak-*"))[:-keep]:
        try:
            old.unlink()
        except Exception:
            pass
    return bak


def save_checkpoint(mode, pages, new_ids):
    CHECKPOINT.write_text(json.dumps({
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": mode,
        "pages": len(pages),
        "new": len(new_ids),
        "last_cursor_ms": pages[-1][1] if pages else None,
        "template_saved_at": load_template().get("saved_at") if load_template() else None,
    }, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true",
                    help="全量：翻到 has_more=0（现在是几页 HTTP，不是几百屏滚动）")
    ap.add_argument("--prune", action="store_true",
                    help="配合 --full：按账号当前状态重建（已取消收藏的移出本地库）。"
                         "只在真翻到 has_more=0 且本轮条数不少于本地一半时才删，写库前自动备份")
    ap.add_argument("--browser", action="store_true", help="强制重新抓 HTTP 模板")
    ap.add_argument("--dry", action="store_true", help="只看状态，不碰网络/浏览器")
    args = ap.parse_args()

    known = known_ids()
    age = template_age_days()
    print(f">>> 本地已有收藏 {len(known)} 条")
    prog.set_stage(prog.STAGE_FAV, 0)        # 页面进度：开始抓收藏
    if age is None:
        print(f">>> 无 HTTP 模板{'（--dry：接下来会自动抓模板 + 翻页）' if args.dry else '，抓模板…'}")
    else:
        print(f">>> HTTP 模板已存 {age:.1f} 天" + ("（--dry 到此为止）" if args.dry else ""))
    if args.dry:
        return 0

    tpl = None
    if not args.browser:
        tpl = load_template()
    if tpl is None:
        tpl = grab_template()
    try:
        pages, new_ids = crawl(known, tpl, full=args.full)
    except TemplateExpired as e:
        print(f">>> 模板失效（{e}），重新抓模板再试一次…")
        tpl = grab_template()
        try:
            pages, new_ids = crawl(known, tpl, full=args.full, quiet=True)
        except TemplateExpired as e2:
            # 刷完模板还是打不通：不是代码问题，是 cookie / 风控 / 网络——
            # 说人话退出（不冒 Traceback，消息框里一眼能看懂）。
            raise SystemExit(
                f"收藏侧打不通：{e2}\n"
                f"    cookie 失效就这样刷新：{sys.executable} douyin_session.py login")

    print(f">>> 翻 {len(pages)} 页，抓到新收藏 {len(new_ids)} 条"
          f"{'（全量模式）' if args.full else ''}")
    if not new_ids and not args.full:
        # 没新条目就不重写库（跟喜欢那边一致的语义），只更新 checkpoint
        save_checkpoint("incremental", pages, new_ids)
        print(f">>> 没有新收藏，数据文件不动（仍是 {len(known)} 条）")
        return 0

    all_ids = set()
    if args.full:
        # 全量模式：本轮抓到的所有条目都算"新行"（id 级去重交给 merge / prune）
        for _c, _lo, lst, _m in pages:
            for raw in lst:
                aid = str(_aweme(raw).get("aweme_id") or "")
                if aid:
                    all_ids.add(aid)
        rows = rows_for(pages, all_ids)
    else:
        rows = rows_for(pages, new_ids)

    if args.prune and not args.full:
        print("!! --prune 必须配合 --full（否则无法判断本轮是否抓全），这次忽略 --prune")

    old_rows = []
    if FAV_JSON.exists():
        try:
            old_rows = json.loads(FAV_JSON.read_text(encoding="utf-8"))
        except Exception:
            old_rows = []

    if args.prune and args.full:
        completed = bool(pages) and not pages[-1][3]        # 最后一页 has_more 为 0 = 真翻到底
        n_scan = len(all_ids)
        floor = max(1, len(old_rows) // 2)
        if not completed:
            print("!! 本轮没翻到 has_more=0（被限流或中断），**不删任何东西**，仍按合并语义写库")
        elif n_scan < floor:
            print("!! 本轮只抓到 %d 条，不到本地库（%d 条）的一半 —— 疑似截断，"
                  "**不删任何东西**，仍按合并语义写库" % (n_scan, len(old_rows)))
        else:
            gone = [r for r in old_rows if r.get("aweme_id") not in all_ids]
            bak = _backup(FAV_JSON)
            print(">>> 覆盖前已备份：%s" % (bak.name if bak else "（备份失败，跳过写入）"))
            if bak is None:
                print("!! 备份失败 —— 为了不丢数据，这次不写库")
                return 1
            out = list(rows)
            for i, r in enumerate(out):
                r["seq"] = i
            write_lib(out, len(out), 0)
            print(">>> 全量重建（--prune）：本地 %d 条 -> %d 条，移出 %d 条已不在账号里的："
                  % (len(old_rows), len(out), len(gone)))
            for r in gone[:20]:
                print("    - %s  %s  %s" % (r.get("aweme_id"),
                                            (r.get("author") or "")[:12],
                                            (r.get("desc") or "")[:26]))
            if len(gone) > 20:
                print("    ...（还有 %d 条，完整差异看备份文件）" % (len(gone) - 20))
            save_checkpoint("full+prune", pages, new_ids)
            return 0

    out, n_new, n_tail = merge(rows, FAV_JSON)
    write_lib(out, n_new, n_tail)
    save_checkpoint("full" if args.full else "incremental", pages, new_ids)
    return 0


if __name__ == "__main__":
    sys.exit(main())
