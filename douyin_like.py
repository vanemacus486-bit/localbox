"""喜欢列表（/aweme/v1/web/aweme/favorite/）抓取 + 快照 —— **滚动备份路径**。

⚠️ 2026-10-09 起日常入口是 `douyin_like_http.py`（纯 HTTP + vendored 签名器
`douyin_signer/`，能任意跳游标、不滚浏览器、不碰 358 屏 DOM 墙）。本脚本降级为备份：
只在签名器失效（上游改了算法）时用。下面这段"不能抄 HTTP 近路"的结论已被推翻，
留作历史依据。

为什么喜欢不能像收藏那样抄 HTTP 近路（这是实测，不是推断）：
  * `douyin_like_probe.py`：原样重放第 1 页 200 正常；改成第 2 页的 max_cursor 立刻回
    `Blocked by ArgusSecurityPlugin Sign Invalid`。
  * `douyin_sig_shape.py`：那条请求带 188 字符的 `a_bogus`（**每页都不同**）+
    `x-secsdk-web-signature` + `bd-ticket-guard-*` 头 —— 签名覆盖了参数，抄不了。
  * `douyin_sign_deep.py`：页面里没有可复用的签名器（只有 `byted_acrawler.frontierSign`，
    签的是 X-Bogus，不是这个接口要的东西）。
所以只能让页面自己发请求、我们钩响应 —— 也就是 `douyin_recon.py` 那套，慢但一定行。

**增量**：喜欢列表是"新的在前"，且每页的 `max_cursor` 就是**喜欢时间的毫秒时间戳**
（跟收藏的 cursor 一个套路），所以从顶部往下滚、连续 STOP_AFTER 页没有新 id 就停。
以后每次更新只滚几屏、几秒钟；第一次全量才慢。

用法:
  venv\\Scripts\\python.exe douyin_like.py                 # 增量（默认，供"更新库"调用）
  venv\\Scripts\\python.exe douyin_like.py --full          # 全量：滚到底，重建整份喜欢库
  venv\\Scripts\\python.exe douyin_like.py --derive douyin_recon/like_XXXX   # 只整理已有分页
  venv\\Scripts\\python.exe douyin_like.py --full --max-scrolls 3000
"""
import argparse
import datetime
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
from bridge_paths import DATA
RECON = HERE / "douyin_recon"
SLUG = "aweme_v1_web_aweme_favorite"
API_MARK = "aweme/v1/web/aweme/favorite"
STOP_AFTER = 2          # 连续这么多页没有新 id 就认为"已经追上本地库了"
KEEP_NODES = 120        # 滚的时候只留最下面这么多节点，其余裁掉（见 PRUNE_JS）


# 为什么要裁 DOM：实测滚到 358 屏、列表 DOM 长到 41 万像素高之后，页面渲染成本爆炸，
# 之后 11 分钟一个新响应都进不来（`page.evaluate` 直接卡住，进程空转）。裁掉视口上方
# 已经抓过的节点、并把 scrollTop 同步回退，既能继续往下加载，也不会跳过任何一页。
PRUNE_JS = """
() => {
  const ok = /(auto|scroll)/;
  let el = null, best = 0;
  for (const e of document.querySelectorAll('div,main,section,ul')) {
    const s = getComputedStyle(e);
    if (!ok.test(s.overflowY)) continue;
    if (e.scrollHeight <= e.clientHeight + 100) continue;
    if (e.clientHeight < 200) continue;
    const score = e.clientHeight * e.scrollHeight;
    if (score > best) { best = score; el = e; }
  }
  if (!el) return {pruned: 0, why: 'no_container'};
  let pruned = 0, freed = 0;
  while (el.children.length > %KEEP%) {
    const first = el.firstElementChild;
    if (!first) break;
    freed += first.getBoundingClientRect().height;
    el.removeChild(first);
    pruned++;
    if (pruned > 600) break;
  }
  if (pruned) el.scrollTop = Math.max(0, el.scrollTop - freed);
  return {pruned: pruned, freed: Math.round(freed), left: el.children.length,
          h: Math.round(el.scrollHeight), top: Math.round(el.scrollTop)};
}
""".replace("%KEEP%", str(KEEP_NODES))


# ---------------------------------------------------------------- 工具

def _ms(v):
    """抖音两种游标：cursor = 毫秒*1000（收藏），max_cursor = 毫秒（喜欢）。统一成毫秒。"""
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


# ---------------------------------------------------------------- 抓取

def crawl(max_scrolls=1500, full=False, known=None, quiet=False):
    """让页面自己滚，钩 favorite 响应落盘。返回 (run_dir, 本轮新条目数)。"""
    from douyin_recon import SCROLL_JS
    from douyin_session import DouyinSession, LIKE_URL

    known = set(known or ())
    run_dir = RECON / ("like_" + time.strftime("%Y%m%d-%H%M%S"))
    run_dir.mkdir(parents=True, exist_ok=True)
    pending = []
    idx = 0
    seen_this_run = set()
    n_new_pages = 0            # 连续"没有新 id"的页数
    total_new = 0
    last_cursor = None
    stop_reason = ""

    def log(*a):
        if not quiet:
            print(*a, flush=True)

    with DouyinSession(headless=False) as s:
        s.assert_logged_in("开始前检查")

        def on_response(resp):
            if API_MARK in resp.url:
                pending.append(resp)

        s.page.on("response", on_response)
        log(">>> 打开抖音喜欢页（会弹出一个 Edge 窗口，别关它）…")
        s.page.goto(LIKE_URL, wait_until="domcontentloaded")
        time.sleep(7)

        def flush(tag):
            nonlocal idx, n_new_pages, total_new, last_cursor
            new_here = 0
            while pending:
                resp = pending.pop(0)
                try:
                    if "json" not in resp.headers.get("content-type", ""):
                        continue
                    body = resp.text()
                    if len(body) < 60:
                        continue
                    obj = json.loads(body)
                except Exception as e:
                    log("  [warn] 读不到响应:", type(e).__name__)
                    continue
                lst = obj.get("aweme_list") or []
                cur = _ms(obj.get("max_cursor"))
                if cur and cur == last_cursor:
                    continue                      # 同一页的重复响应
                last_cursor = cur
                idx += 1
                (run_dir / "{}_{}_{:04d}.json".format(tag, SLUG, idx)).write_text(
                    body, encoding="utf-8")
                n_new = 0
                for raw in lst:
                    aid = str(_aweme(raw).get("aweme_id") or "")
                    if aid and aid not in seen_this_run:
                        seen_this_run.add(aid)
                        if aid not in known:
                            n_new += 1
                total_new += n_new
                new_here += n_new
                n_new_pages = n_new_pages + 1 if (lst and n_new == 0) else 0
                if not quiet and (idx <= 2 or idx % 10 == 0):
                    log("     页 {:3}: {:2} 条 (新增 {:2}) 爬取累计 {:5} · 本轮新 {:4} · "
                        "喜欢时间 {:16} has_more={}".format(
                            idx, len(lst), n_new, len(seen_this_run), total_new,
                            _fmt(cur) if cur else "?", obj.get("has_more")))
            return new_here

        flush("s0000")
        s.page.set_default_timeout(45000)      # 页面卡死时别无限期挂在 evaluate 上
        stall, last_sig, dead, pruned_total = 0, None, 0, 0
        for i in range(1, max_scrolls + 1):
            try:
                info = s.page.evaluate(SCROLL_JS)
            except Exception as e:
                dead += 1
                log("  !! 滚屏求值失败（{}）：{}".format(type(e).__name__, str(e)[:80]))
                if dead >= 3:
                    stop_reason = "页面不再响应（evaluate 连续失败）"
                    break
                continue
            time.sleep(1.2)
            before = idx
            newest = flush("s{:04d}".format(i))
            # 用"有没有落下新分页"而不是"有没有新条目"判断空转：增量模式下前面那些页
            # 全都已经在本库里，新条目天然是 0（照条目算会误判成卡死）。
            got_page = idx > before
            if i == 1 and not seen_this_run:
                log(">>> !! 喜欢列表没渲染出来（一条都没抓到），先别继续")
            if full:
                # 深度滚动才裁 DOM。**注意：这条路径没验证完**（v1 裁完把站点自己的
                # "到底加载"打乱，滚到 37 页就不再加载；v2 还没验），所以默认不走，
                # 免得为了挖老数据把账号往风控上推。
                try:
                    pr = s.page.evaluate(PRUNE_JS)
                except Exception:
                    pr = None
                if pr and pr.get("pruned"):
                    pruned_total += pr["pruned"]
                    info["top"], info["h"] = pr.get("top", info["top"]), pr.get("h", info["h"])
            sig = "{}/{}".format(info["top"], info["h"])
            stall = stall + 1 if sig == last_sig else 0
            last_sig = sig
            dead = 0 if got_page else dead + 1
            if not quiet and (i % 5 == 0 or newest):
                log("  滚 {:4}/{}  累计 {:5} 条 · 本轮新 {:4} · 停滞 {} · 空转 {} · 已裁 {} 节点".format(
                    i, max_scrolls, len(seen_this_run), total_new, stall, dead, pruned_total))
            if not full and n_new_pages >= STOP_AFTER:
                stop_reason = "追上本地库（连续 {} 页没有新条目）".format(n_new_pages)
                break
            if dead >= 25:
                stop_reason = "连续 25 屏没有落下任何新分页 —— 页面卡住了"
                break
            if stall >= 8 and info["top"] + info["ch"] >= info["h"] - 50:
                stop_reason = "滚到底了"
                break
        else:
            stop_reason = "到滚屏上限 {}".format(max_scrolls)
        flush("s9999")

    log(">>> 停止原因:", stop_reason or "正常结束")
    log(">>> 本轮抓到 {} 条（含重复），新增 {} 条；原始分页 -> {}".format(
        len(seen_this_run), total_new, run_dir))
    return run_dir, total_new


# ---------------------------------------------------------------- 整理

def derive(run_dir, prev_hi=None):
    """把分页响应整理成条目表，反推「喜欢时间」窗口（跟收藏同一套反推逻辑）。"""
    run_dir = Path(run_dir)
    files = []
    for f in run_dir.glob("*{}*.json".format(SLUG)):
        m = re.match(r"s(\d+)_", f.name)
        tail = re.search(r"_(\d+)\.json$", f.name)
        # 先按滚屏序号，再按文件内序号（数字比大小，别让 "1000" 排到 "998" 前面）
        files.append(((int(m.group(1)) if m else -1),
                      int(tail.group(1)) if tail else 0, f.name, f))
    files.sort()

    prev_hi = prev_hi or datetime.datetime.now().timestamp() * 1000
    items, order, prev_cursor, semis = {}, [], None, 0
    for _, _, _, f in files:
        try:
            obj = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        lst = obj.get("aweme_list") or []
        cur = _ms(obj.get("max_cursor"))
        if not lst or cur is None or cur == prev_cursor:
            continue
        hi, lo = prev_hi, cur
        y_hi, y_lo = _year(hi), _year(lo)
        if y_lo is None or not (2000 <= y_lo <= 2100) or hi <= lo:
            year, confident, win = (y_hi or 0), False, "?"
        else:
            midpoint = (hi + lo) / 2
            confident = y_hi == y_lo
            year = y_lo if confident else (_year(midpoint) or y_lo)
            win = "{} ~ {}".format(_fmt(lo, False), _fmt(hi, False))
        if not confident:
            semis += 1
        prev_cursor = prev_hi = lo
        for raw in lst:
            it = _aweme(raw)
            aid = str(it.get("aweme_id") or "")
            if not aid or aid in items:
                continue
            author = it.get("author") or {}
            stats = it.get("statistics") or {}
            video = it.get("video") or {}
            items[aid] = {
                "aweme_id": aid,
                "seq": len(order),
                "desc": (it.get("desc") or "").replace("\n", " ").strip(),
                "author": author.get("nickname", ""),
                "author_uid": author.get("uid"),
                "create_time": it.get("create_time"),
                "publish": _fmt((it.get("create_time") or 0) * 1000),
                "duration_ms": video.get("duration"),
                "digg": stats.get("digg_count"),
                "url": "https://www.douyin.com/video/{}".format(aid),
                "cover": ((video.get("cover") or {}).get("url_list") or [""])[0],
                "like_year": year,
                "like_confident": confident,
                "like_window": win,
            }
            order.append(aid)
    return [items[a] for a in order], semis, len(files)


def merge(rows, old_path):
    """把本轮（较新）跟已有库合并：新的在前，老的按 id 去重接在后面。"""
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


def deepest_run():
    """挑"滚得最深"的那一轮 —— 每次抓取都从顶部开始，所以页数最多的那轮覆盖最全。"""
    best, best_n = None, -1
    for d in RECON.glob("like_*"):
        n = len(list(d.glob("*{}*.json".format(SLUG))))
        if n > best_n:
            best, best_n = d, n
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true",
                    help="全量：抓取时滚到底；整理时用整份重建（而不是跟旧库合并）")
    ap.add_argument("--max-scrolls", type=int, default=1500)
    ap.add_argument("--force", action="store_true", help="允许用更少的条目覆盖现有库")
    ap.add_argument("--derive", nargs="*", metavar="RUN_DIR",
                    help="不抓取，只整理已有分页；不给目录就自动挑滚得最深的一轮")
    args = ap.parse_args()

    old_path = DATA / "likes.json"
    old_rows = []
    if old_path.exists():
        try:
            old_rows = json.loads(old_path.read_text(encoding="utf-8"))
        except Exception:
            old_rows = []
    known = {r["aweme_id"] for r in old_rows}
    print(">>> 本地已有喜欢 {} 条".format(len(known)))

    if args.full and args.derive is None:
        print("!! 提醒：全量抓取要滚几十到几百屏，2026-10-07 实测这种密集长滚会触发抖音风控。")
        print("   除非确实要挖很久以前的老数据，否则用默认的增量就好（几秒钟）。")
        time.sleep(5)

    if args.derive is not None:
        if args.derive:
            run_dir = Path(args.derive[0])
        else:
            run_dir = deepest_run()
        if run_dir is None:
            print("!! douyin_recon/ 里没有 like_* 目录可整理")
            return 1
        print(">>> 只整理，不抓取：{}".format(run_dir))
    else:
        run_dir, new_n = crawl(max_scrolls=args.max_scrolls, full=args.full, known=known)
        if new_n == 0 and not args.full:
            print(">>> 没有新喜欢，数据文件不动（旧库仍 {} 条）".format(len(old_rows)))
            return

    rows, semis, nfiles = derive(run_dir)
    print(">>> 本轮整理出 {} 条（{} 个分页文件，跨季边界 {} 页）".format(len(rows), nfiles, semis))

    if args.full or not old_rows:
        if old_rows and len(rows) < len(old_rows) and not args.force:
            print("!! 整理出 {} 条，比现有库 {} 条还少 —— 拒绝用更少的覆盖"
                  "（短测试或半截抓取都会这样）。改成合并；确实要覆盖就加 --force".format(
                      len(rows), len(old_rows)))
            out, n_new, n_tail = merge(rows, old_path)
            print(">>> 合并：本轮覆盖图中 {} 条中最新的部分 + 旧库保留 {} 条 = {} 条".format(
                len(rows), n_tail, len(out)))
        else:
            out = rows
            for i, r in enumerate(out):
                r["seq"] = i
    else:
        out, n_new, n_tail = merge(rows, old_path)
        print(">>> 合并：本轮新 {} 条 + 旧库保留 {} 条 = {} 条".format(n_new, n_tail, len(out)))

    DATA.mkdir(exist_ok=True)
    (DATA / "likes.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    with (DATA / "likes.jsonl").open("w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    years, conf = {}, {}
    for r in out:
        years[r["like_year"]] = years.get(r["like_year"], 0) + 1
        conf[r["like_confident"]] = conf.get(r["like_confident"], 0) + 1
    print("=== 喜欢库 {} 条 -> {}".format(len(out), DATA / "likes.json"))
    print("=== 年份待定 {} 条；时间跨度 {} -> {}".format(
        conf.get(False, 0), out[-1]["like_window"], out[0]["like_window"]))
    for y in sorted(years):
        print("   {}: {:5} 条  {}".format(y, years[y], "#" * min(60, years[y] // 40)))


if __name__ == "__main__":
    sys.exit(main())
