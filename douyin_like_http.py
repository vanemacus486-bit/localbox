"""喜欢列表（/aweme/v1/web/aweme/favorite/）的**纯 HTTP** 增量/全量 —— 取代浏览器滚动。

为什么现在能这么干（2026-10-09 实测，推翻 10-07 的结论）：
  之前判定"喜欢只能滚浏览器"，依据是 `a_bogus`（每页不同）+ `x-secsdk-web-signature`
  + `bd-ticket-guard-*` 抄不了、页面里也没有可复用的签名器。这套签名器我们借到了：
  `cv-cat/DouYin_Spider`（3.3k★）把它们全做成了纯 Python，已 vendor 进
  `douyin_signer/`（见其 README 的来源与同步方式；只有 builder/ + utils/，不碰它的
  爬虫/live/creator 代码）。

实测（旧 cookie 都行）：cursor=0 → 19 条 JSON，1.4s；cursor=2025-08-01 → 14 条那时的
条目、**没被拦**；连翻 5 页游标严格递减零重复。

**限流（2026-10-09 真的撞上）**：连续发约 1900 次请求（45 分钟）后，接口开始返回
`HTTP 200 / content-length: 0 / content-type: text/plain` 的**空体** —— 这是软限流，
不是 cookie 失效（cookie 失效是 HTML 拦截壳）。所以：
  * 空体/非 200 → `Blocked`，**不重抓模板、不重头**；`--wait-limit` 给一段等待预算时
    会按 60/120/300/600 秒递增自己等，恢复了接着翻；
  * HTML 壳 → `TemplateExpired`，重抓 cookie 后**从 checkpoint 断点续跑**（绝不回到第 1 页）；
  * `--delay` 可以放慢页间隔（深扫建议 1.5~2s）。

用法:
  venv\\Scripts\\python.exe douyin_like_http.py              # 增量（供 update.ps1 调用）
  venv\\Scripts\\python.exe douyin_like_http.py --full       # 全量：翻到 has_more=0
  venv\\Scripts\\python.exe douyin_like_http.py --full --resume --delay 1.5 --wait-limit 5400
  venv\\Scripts\\python.exe douyin_like_http.py --derive       # 从最近一轮的分页重建 likes.json
  venv\\Scripts\\python.exe douyin_like_http.py --dry        # 只看状态，不碰网络
  venv\\Scripts\\python.exe douyin_like_http.py --browser    # 强制重抓 cookie 模板

产物：分页原始响应落 `douyin_data/like_http_runs/<时间戳>/`（命名沿用滚动版的
`s%04d_aweme_v1_web_aweme_favorite_%d.json`，所以 `douyin_like.py --derive` 也能读），
进度落 `douyin_data/like_http_checkpoint.json`（每页写一次）。
覆盖 likes.json 前会自动留 `likes.json.bak-<时间戳>`（保留最近 3 份）。
"""
import argparse
import datetime
import json
import os
import shutil
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).parent
from bridge_paths import DATA
SIGNER = HERE / "douyin_signer"
if str(SIGNER) not in sys.path:
    sys.path.insert(0, str(SIGNER))

import douyin_like                                  # noqa: E402  复用 _ms/_fmt/merge/derive
import bridge_progress as prog                      # noqa: E402  进度图（页面轮询它）
from douyin_fav_http import (                       # noqa: E402  复用 cookie 模板逻辑
    TemplateExpired, grab_template, load_template, template_age_days,
)

SLUG = "aweme_v1_web_aweme_favorite"
RUNS = DATA / "like_http_runs"
CHECKPOINT = DATA / "like_http_checkpoint.json"
LIKES = DATA / "likes.json"

# 自己账号的 sec_user_id（2026-10-06 浏览器实录里那条 favorite 请求带的）
DEFAULT_SEC = "MS4wLjABAAAAOhueimMbKHsu4RxzVOlt5s2kchmO2RlHdtsYAO1I6Vc"

COUNT = "20"          # 实测可用（站点实录是 18，都行）
STOP_AFTER = 2        # 增量：连续这么多页没有新 id 就认为追上本地库
MAX_PAGES = 6000      # --full 的安全上限（防跑飞）；真到顶会在 main 里报错，不假装扫完
DELAY = 0.6           # 页间隔默认值，可用 --delay 调大
RETRY_BACKOFF = (2, 8, 20)      # 单页重试间隔（秒）
WAIT_STEPS = (60, 120, 300, 600)  # 被限流后的等待阶梯（秒），受 --wait-limit 预算约束


# ---------------------------------------------------------------- 签名/请求

class Auth:
    """只喂 Params/Header 需要的字段；不做登录/creator 那套网络初始化。"""

    def __init__(self, cookie_str, webid=""):
        from utils.dy_util import trans_cookies
        self.cookie = trans_cookies(cookie_str)
        self.cookie.pop("msToken", None)     # 真实请求的 msToken 只在 query 里
        self.webid = webid or ""
        self.private_key = None              # 没有 bd-ticket 私钥 → 不带头，只读够用
        self.ticket = None
        self.ts_sign = ""
        self.client_cert = ""

    @property
    def cookie_str(self):
        return "; ".join("%s=%s" % (k, v) for k, v in self.cookie.items())


class Blocked(RuntimeError):
    """空体 / 非 200 —— 通常是限流，不是 cookie 失效（别误判成后者去重抓模板）。"""


def _webid_from_template(tpl):
    """模板 URL 里那串 webid 是浏览器当时的真实设备号，直接用最稳。"""
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(tpl["url"]).query)
        return (q.get("webid") or [""])[0]
    except Exception:
        return ""


def build_url(auth, sec_id, max_cursor):
    """按 DouYin_Spider 的 get_user_favorite 原样组参数并签名，返回可直发的 URL。"""
    from builder.header import HeaderBuilder, HeaderType
    from builder.params import Params

    refer = "https://www.douyin.com/user/%s?showTab=like" % sec_id
    headers = HeaderBuilder.build(HeaderType.GET)
    headers.set_referer(refer)
    headers.with_uifid(auth)
    headers.with_bd_readonly(auth)          # 无 private_key 时是 no-op

    p = Params()
    p.add_param("device_platform", "webapp")
    p.add_param("aid", "6383")
    p.add_param("channel", "channel_pc_web")
    p.add_param("sec_user_id", sec_id)
    p.add_param("max_cursor", str(max_cursor))
    p.add_param("min_cursor", "0")
    p.add_param("whale_cut_token", "")
    p.add_param("cut_version", "1")
    p.add_param("count", COUNT)
    p.add_param("publish_video_strategy_type", "2")
    p.with_platform(round_trip_time="0")
    p.with_web_id(auth=auth, url=refer)
    p.with_uifid(auth)
    p.with_verify_fp(auth)
    p.with_a_bogus()                        # 实录里这个接口不带 msToken
    url = p.signed_url("https://www.douyin.com/aweme/v1/web/aweme/favorite/", auth)
    return url, headers.get()


def _fetch(auth, url, headers):
    """发一次请求，返回 (j | None, err | None)。HTTP/网络异常都归到 Blocked。"""
    from utils import http_client as requests
    try:
        r = requests.get(url, headers=headers, cookies=auth.cookie,
                         verify=True, timeout=40)
    except Exception as e:
        return None, Blocked("请求异常：%s" % e)
    body = r.text
    if r.status_code != 200:
        return None, Blocked("HTTP %s" % r.status_code)
    if not body.strip():
        return None, Blocked("空响应（HTTP 200 / content-length: 0）")
    if body.lstrip().startswith("<"):
        raise TemplateExpired("返回 HTML 拦截壳 —— cookie 过期")
    try:
        j = json.loads(body)
    except ValueError:
        raise TemplateExpired("响应不是 JSON：%r" % body[:120])
    if j.get("status_code") not in (0, None):
        raise TemplateExpired("status_code=%s（%s）"
                              % (j.get("status_code"), str(j)[:120]))
    return j, None


def http_page(auth, sec_id, max_cursor, wait_limit=0, quiet=True):
    """翻一页。

    * 空体/非 200 = 限流 → 先 2/8/20 秒重试，再（可选）按 60/120/300/600 秒递增等，
      总等待不超过 `wait_limit`；
    * HTML 壳 / 非 JSON / status_code!=0 = cookie 或签名问题 → TemplateExpired（调用方刷新 cookie）。
    """
    url, headers = build_url(auth, sec_id, max_cursor)
    err = None
    for attempt in range(len(RETRY_BACKOFF) + 1):
        j, err = _fetch(auth, url, headers)
        if j is not None:
            return j
        if attempt < len(RETRY_BACKOFF):
            time.sleep(RETRY_BACKOFF[attempt])
    if isinstance(err, Blocked) and wait_limit > 0:
        waited, i = 0, 0
        # 页面进度：等待期间显示"被限流，正在等恢复"（否则页面一直停在上一页的计数上，
        # 看起来像卡住了）
        prog.set_stage(prog.STAGE_LIMITED, 0)
        # 阶梯用完了就按最后一档（600 秒）一直循环，直到把 wait_limit 预算耗完。
        # 2026-10-09 教训：写成 `for step in WAIT_STEPS` 时最长只等 4 档共 18 分钟，
        # --wait-limit 5400 完全没生效。
        while waited < wait_limit:
            step = WAIT_STEPS[min(i, len(WAIT_STEPS) - 1)]
            if waited + step > wait_limit:
                break
            if not quiet:
                print(">>> 被限流（%s），等 %d 秒再试（已等 %d/%d 秒）"
                      % (err, step, waited, wait_limit), flush=True)
            time.sleep(step)
            waited += step
            i += 1
            j, _e = _fetch(auth, url, headers)
            if j is not None:
                if not quiet:
                    print(">>> 恢复了（共等 %d 秒），接着翻" % waited, flush=True)
                return j
    raise err


# ---------------------------------------------------------------- 分页落盘

class CursorStalled(RuntimeError):
    """服务器忽略了游标（返回的还是顶部那几页）—— 别把重复页写进分页目录。"""


def _page_name(no):
    return "s%04d_%s_%d.json" % (no, SLUG, no)


def _save_page(run_dir, no, obj):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / _page_name(no)).write_text(
        json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _save_checkpoint(run_dir, page_no, next_cursor, new_ids, mode):
    CHECKPOINT.write_text(json.dumps({
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": mode,
        "run_dir": str(run_dir) if run_dir else None,
        "pages": page_no,
        "new": len(new_ids),
        # next_cursor 是**响应原样的字符串**（续跑时直接发出去，别转 float）；
        # next_cursor_ms 只给人看。
        "next_cursor": str(next_cursor) if next_cursor not in (None, "") else None,
        "next_cursor_ms": douyin_like._ms(next_cursor),
        "saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def read_position():
    """从 checkpoint 读续跑位置 → (run_dir, page_no, cursor)，不可用返回 None。"""
    if not CHECKPOINT.exists():
        return None
    try:
        cp = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
        run_dir = Path(cp["run_dir"]) if cp.get("run_dir") else None
        cur = str(cp.get("next_cursor") or "")
        if run_dir is None or not run_dir.exists() or not cur.isdigit():
            return None
        return run_dir, int(cp.get("pages") or 0) + 1, cur
    except Exception:
        return None


# ---------------------------------------------------------------- 抓取

def crawl(auth, sec_id, known, full=False, quiet=False, run_dir=None, start_cursor="0",
          start_page=1, max_pages=MAX_PAGES, delay=DELAY, wait_limit=0):
    """翻页。返回 (pages, new_ids, run_dir, last_cursor)。每页落盘 + 存 checkpoint。

    游标一律用**响应里原样的字符串**（`max_cursor`），不做 float 往返：
    实测 2026-10-09 —— 把 `1791250180000.0` 这种带小数点的游标发出去，服务器不报错，
    直接当成"从头开始"返回第 1 页，页文件重复、反推的年份窗口也跟着错。
    """
    def log(*a):
        if not quiet:
            print(*a, flush=True)

    pages, seen = [], set()
    new_ids, cursor, page_no, stall = set(), str(start_cursor), start_page, 0
    first = True
    while page_no - start_page < max_pages:
        t0 = time.time()
        j = http_page(auth, sec_id, cursor, wait_limit=wait_limit, quiet=quiet)
        lst = j.get("aweme_list") or []
        raw = j.get("max_cursor")
        nxt = "" if raw in (None, "") else str(raw)
        if not first:
            cm, nm = douyin_like._ms(cursor), douyin_like._ms(nxt)
            # 只有"返回的游标比请求的还新"才是服务器忽略游标（就是 float 往返那个事故）。
            # 相等时不算事故：下面的 `nxt == cursor` 会优雅收工（100ms 粒度的批量喜欢区段里
            # 同游标重复出现是可能的，不该当成错误炸掉）。
            if cm and nm and nm > cm:
                raise CursorStalled(
                    "第 %d 页：请求 cursor=%s，返回 max_cursor=%s（游标反而倒退/回到顶部）——"
                    "服务器把游标忽略了，停在这里，别让重复页污染分页目录"
                    % (page_no, cursor, nxt))
        first = False
        if run_dir is not None:
            _save_page(run_dir, page_no, j)
        _save_checkpoint(run_dir, page_no, nxt, new_ids, "full" if full else "incremental")
        page_new = 0
        for item in lst:
            aid = str(douyin_like._aweme(item).get("aweme_id") or "")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            if aid not in known:
                page_new += 1
                new_ids.add(aid)
        pages.append((cursor, douyin_like._ms(nxt), lst, j.get("has_more")))
        stall = stall + 1 if page_new == 0 else 0
        log(">>> 第 %d 页 cursor=%-15s 条数=%2d 新=%2d has_more=%s (%.1fs)"
            % (page_no, cursor, len(lst), page_new, j.get("has_more"), time.time() - t0))
        prog.set_stage(prog.STAGE_LIKE, len(new_ids))    # 页面进度：本轮已抓到的新条数
        page_no += 1
        if not full and stall >= STOP_AFTER:
            log(">>> 追上本地库（连续 %d 页没有新 id），停" % stall)
            break
        if not j.get("has_more") or not nxt or nxt == cursor:
            log(">>> 到底了（has_more=0 / 游标不再前进）")
            break
        cursor = nxt
        time.sleep(delay)
    return pages, new_ids, run_dir, cursor


# ---------------------------------------------------------------- 整理/写库

def _backup(path, keep=3):
    """覆盖前留证据：likes.json -> likes.json.bak-<时间戳>，只留最新的 keep 份。

    2026-10-09 教训：全量扫直接覆盖 likes.json，事后想核对"少了哪几条"只能去翻
    Bridge.html 里的旧快照，太难了。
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


def write_lib(rows):
    DATA.mkdir(exist_ok=True)
    _backup(LIKES)
    out = rows
    for i, r in enumerate(out):
        r["seq"] = i
    LIKES.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    with (DATA / "likes.jsonl").open("w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    years, conf = {}, {}
    for r in out:
        years[r["like_year"]] = years.get(r["like_year"], 0) + 1
        conf[r["like_confident"]] = conf.get(r["like_confident"], 0) + 1
    print("=== 喜欢库 %d 条 -> %s" % (len(out), LIKES))
    print("=== 年份待定 %d 条；时间跨度 %s -> %s"
          % (conf.get(False, 0), out[-1]["like_window"], out[0]["like_window"]))
    for y in sorted(years):
        print("   %-6s %5d 条  %s" % (y, years[y], "#" * min(60, years[y] // 40)))


_COMPLETE_MARKER = ".run-complete.json"


def _write_completion_marker(run_dir, mode, pages):
    """明确的成功证据：只有本轮抓取+写库都成功后调用；中断/失败目录不会有它。"""
    if run_dir is None:
        return
    run_dir = Path(run_dir)
    tmp = None
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        tmp = run_dir / (_COMPLETE_MARKER + "." + str(os.getpid()) + ".tmp")
        tmp.write_text(json.dumps({
            "complete": True,
            "mode": mode,
            "pages": pages,
            "completed_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, run_dir / _COMPLETE_MARKER)
    except Exception:
        if tmp is not None:
            try:
                tmp.unlink()
            except Exception:
                pass


def _auto_manage_history():
    """同步成功后顺带无损归档旧的已完成运行；失败不影响本轮同步结果。"""
    try:
        from sync_history import auto_manage
        result = auto_manage(DATA)
        archived = result.get("archived") or []
        if archived:
            print(">>> 历史归档：%d 个旧运行目录，节省约 %.1f MB"
                  % (len(archived), result.get("saved_bytes", 0) / 1048576.0))
        elif result.get("errors"):
            print(">>> 历史归档未执行（原数据保留）：%s"
                  % result["errors"][0].get("error", "未知错误"))
    except Exception as e:
        print(">>> 历史归档跳过：%s" % type(e).__name__)


def run_from_dir(run_dir, full=False, force=False):
    rows, semis, nfiles = douyin_like.derive(run_dir)
    print(">>> 整理出 %d 条（%d 个分页文件，跨年边界 %d 页）" % (len(rows), nfiles, semis))
    old_rows = []
    if LIKES.exists():
        try:
            old_rows = json.loads(LIKES.read_text(encoding="utf-8"))
        except Exception:
            old_rows = []
    if full or not old_rows:
        if old_rows and len(rows) < len(old_rows) and not force:
            print("!! 整理出 %d 条，比现有库 %d 条还少 —— 拒绝用更少的覆盖，改合并"
                  % (len(rows), len(old_rows)))
            out, n_new, n_tail = douyin_like.merge(rows, LIKES)
            print(">>> 合并：本轮 %d 条 + 旧库保留 %d 条 = %d 条" % (n_new, n_tail, len(out)))
        else:
            out = rows
    else:
        out, n_new, n_tail = douyin_like.merge(rows, LIKES)
        print(">>> 合并：本轮新 %d 条 + 旧库保留 %d 条 = %d 条" % (n_new, n_tail, len(out)))
    write_lib(out)
    return 0


def latest_run():
    if not RUNS.exists():
        return None
    dirs = [d for d in RUNS.iterdir() if d.is_dir() and any(d.glob("s*.json"))]
    return max(dirs, key=lambda d: d.name) if dirs else None


def _dir_size(path):
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def prune_inc(keep=10):
    """只留最近 keep 个增量的 inc_* 目录（它们只是当次窗口反推的中间产物）。"""
    if not RUNS.exists():
        return 0
    dirs = sorted((d for d in RUNS.iterdir() if d.is_dir() and d.name.startswith("inc_")),
                  key=lambda d: d.name)
    freed = 0
    for d in dirs[:-keep]:
        freed += _dir_size(d)
        shutil.rmtree(d, ignore_errors=True)
    return freed


def prune_runs(keep=0):
    """删掉分页存档目录（`--prune-runs`）。全量扫会写 1.7GB 级的分页文件，
    扫完 `has_more=0` 之后这些只剩"对账/重推"用途 —— 用户 2026-10-09 明确不要了。
    keep=0 表示连最近一轮也删（默认，因为这些页已经灌进 likes.json 了）。"""
    if not RUNS.exists():
        return 0, 0
    dirs = sorted((d for d in RUNS.iterdir() if d.is_dir()), key=lambda d: d.name)
    freed, n = 0, 0
    for d in dirs[:len(dirs) - keep] if keep else dirs:
        freed += _dir_size(d)
        shutil.rmtree(d, ignore_errors=True)
        n += 1
    return freed, n


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="全量：翻到 has_more=0")
    ap.add_argument("--resume", action="store_true",
                    help="--full 时从 checkpoint 的断点继续（不重头）")
    ap.add_argument("--derive", nargs="?", const="__latest__", metavar="RUN_DIR",
                    help="不抓取，从分页目录重建 likes.json（不给目录就取最近一轮）")
    ap.add_argument("--force", action="store_true", help="允许用更少的条目覆盖现有库")
    ap.add_argument("--sec-id", default=DEFAULT_SEC)
    ap.add_argument("--max-pages", type=int, default=MAX_PAGES)
    ap.add_argument("--delay", type=float, default=DELAY, help="页间隔秒数（深扫建议 1.5~2）")
    ap.add_argument("--wait-limit", type=int, default=0,
                    help="被限流时最多等这么多秒（0=不等，直接退出）")
    ap.add_argument("--browser", action="store_true", help="强制重抓 cookie 模板")
    ap.add_argument("--prune-runs", action="store_true",
                    help="清掉 like_http_runs/ 里的分页存档（全量扫会写 1.7GB 级），然后退出")
    ap.add_argument("--dry", action="store_true", help="只看状态，不碰网络/浏览器")
    args = ap.parse_args()

    if args.prune_runs:
        freed, n = prune_runs()
        print(">>> 删了 %d 个分页目录，释放 %.1f MB" % (n, freed / 1048576.0))
        return 0

    old_rows = []
    if LIKES.exists():
        try:
            old_rows = json.loads(LIKES.read_text(encoding="utf-8"))
        except Exception:
            old_rows = []
    known = {r["aweme_id"] for r in old_rows}
    print(">>> 本地已有喜欢 %d 条" % len(known))

    if args.derive is not None:
        run_dir = latest_run() if args.derive == "__latest__" else Path(args.derive)
        if run_dir is None or not run_dir.exists():
            print("!! 没有可分页目录（%s）" % run_dir)
            return 1
        print(">>> 只整理，不抓取：%s" % run_dir)
        return run_from_dir(run_dir, full=args.full, force=args.force)

    age = template_age_days()
    if age is None:
        print(">>> 无 cookie 模板%s"
              % ("（--dry：接下来会自动抓模板 + 翻页）" if args.dry else "，抓模板…"))
    else:
        print(">>> cookie 模板已存 %.1f 天%s" % (age, "（--dry 到此为止）" if args.dry else ""))
    if args.dry:
        pos = read_position()
        if pos:
            print(">>> 上次进度：%s 第 %d 页 cursor=%s"
                  % (pos[0].name, pos[1], pos[2]))
        elif CHECKPOINT.exists():
            print(">>> checkpoint 存在但不可用（没有可用断点）")
        return 0

    tpl = None if args.browser else load_template()
    if tpl is None:
        tpl = grab_template()

    run_dir, start_cursor, start_page = None, "0", 1
    if args.full:
        pos = read_position() if args.resume else None
        if pos:
            run_dir, start_page, start_cursor = pos
            print(">>> 续跑：%s 第 %d 页 cursor=%s" % (run_dir, start_page, start_cursor))
        else:
            run_dir = RUNS / datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            print(">>> 全量：分页落 %s（中断/被限流后 --full --resume 可续）" % run_dir)

    refreshes = 0
    while True:
        auth = Auth(tpl["cookie"], _webid_from_template(tpl))
        try:
            pages, new_ids, rdir, last_cursor = crawl(
                auth, args.sec_id, known, full=args.full,
                run_dir=run_dir if args.full else None,
                start_cursor=start_cursor, start_page=start_page,
                max_pages=args.max_pages, delay=args.delay, wait_limit=args.wait_limit)
            break
        except CursorStalled as e:
            print("!! %s" % e)
            print("!! 已停止（这次没有把重复页写进分页目录）。续跑：--full --resume")
            return 1
        except Blocked as e:
            print("!! 被限流/拦截：%s" % e)
            print("!! 分页目录和 checkpoint 都在，**没有重头**。"
                  "过一会儿再 --full --resume，或加 --wait-limit 让它自己等")
            return 3
        except TemplateExpired as e:
            refreshes += 1
            if refreshes > 2:
                print("!! cookie 刷新两次仍失败：%s" % e)
                return 1
            print(">>> cookie 失效（%s），重抓模板后**从断点继续**（不重头）" % e)
            tpl = grab_template()
            if args.full:
                pos = read_position()
                if pos:
                    run_dir, start_page, start_cursor = pos
                    print(">>> 断点：%s 第 %d 页 cursor=%s" % (run_dir, start_page, start_cursor))

    print(">>> 翻 %d 页，抓到新喜欢 %d 条%s"
          % (len(pages), len(new_ids), "（全量模式）" if args.full else ""))

    if not args.full:
        if not new_ids:
            print(">>> 没有新喜欢，数据文件不动（仍是 %d 条）" % len(known))
            _auto_manage_history()
            return 0
        # 增量：本轮的页也要有个目录才能复用 derive 的窗口反推
        tmp = RUNS / ("inc_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        for i, (_c, _lo, lst, _m) in enumerate(pages, 1):
            tmp.mkdir(parents=True, exist_ok=True)
            _save_page(tmp, i, {"aweme_list": lst, "max_cursor": _lo})
        prune_inc(keep=10)      # 增量目录只是当次推导用，别攒成一堆
        # derive 按文件里每个分页的 max_cursor 递推窗口，第一页的上界是"现在"
        # （跟滚动版一致）—— 文件名按页序排列已保证顺序。
        rc = run_from_dir(tmp, full=False, force=True)
        if rc == 0:
            _write_completion_marker(tmp, "incremental", len(pages))
            _auto_manage_history()
        return rc

    if not pages:
        print("!! 一页都没抓到")
        return 1
    rc = run_from_dir(rdir, full=args.full, force=args.force)
    if pages[-1][3]:
        # 到页数上限时 has_more 还是 1 = 还有更老的数据没抓。别让"退出码 0"骗人。
        print("!! 到 --max-pages %d 时 has_more 还是 1 —— 这轮**不是全量**（已把抓到的写进库）"
              % args.max_pages)
        print("!! 继续：venv\\Scripts\\python.exe douyin_like_http.py --full --resume --max-pages 6000")
        return 2
    if rc == 0:
        _write_completion_marker(rdir, "full", len(pages))
        _auto_manage_history()
    return rc


if __name__ == "__main__":
    sys.exit(main())
