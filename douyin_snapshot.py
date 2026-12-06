"""把一次收藏爬取的原始响应，整理成带「收藏年份」的正式快照。

为什么收藏年份要反推：listcollection 的条目里**没有收藏时间字段**（只有视频发布
时间 create_time）。但每个分页响应带一个 cursor，实测 cursor/1000 = 毫秒时间戳，
且 93 页单调递减（2026-10 → 2022-12）。所以：

    第 i 页条目的收藏时间 ∈ (cursor_i, cursor_{i-1}]

一页 5-10 条，误差 ±1 页。落在同一年的标 confident=True；跨年边界的标 False，
在 review 网页上会单独提示，让用户自己定夺。

用法:
  venv\\Scripts\\python.exe douyin_snapshot.py import   # 用已有 douyin_recon/ 最新一轮
  venv\\Scripts\\python.exe douyin_snapshot.py import douyin_recon\\collect_XXX
  venv\\Scripts\\python.exe douyin_snapshot.py crawl    # 先重新爬一遍收藏再整理
"""
import datetime
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE / "douyin_data"


def _aweme(item):
    return item.get("aweme_info") if isinstance(item.get("aweme_info"), dict) else item


def _fmt(ms, with_time=True):
    try:
        d = datetime.datetime.fromtimestamp(ms / 1000)
        return d.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
    except Exception:
        return "?"


def _year(ms):
    """越界的 cursor 会让 fromtimestamp 抛 OSError(22)，这里吞掉并交回 None。"""
    try:
        return datetime.datetime.fromtimestamp(ms / 1000).year
    except Exception:
        return None


def derive(run_dir, tab="collect"):
    """从原始响应推出条目表，带收藏年份。只吃 listcollection（收藏），不吃 aweme/favorite。"""
    run_dir = Path(run_dir)
    pat = "*listcollection*.json" if tab == "collect" else "*aweme_favorite*.json"
    files = sorted(run_dir.glob(pat))

    def sort_key(f):
        m = re.match(r"s(\d+)_", f.name)
        return (int(m.group(1)) if m else -1, f.name)

    files.sort(key=sort_key)

    now_ms = datetime.datetime.now().timestamp() * 1000
    prev_cursor = now_ms
    items, order = {}, []
    ambiguous = 0
    for f in files:
        try:
            obj = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        lst = obj.get("aweme_list") or []
        cur = obj.get("cursor")
        if not lst or not cur:
            continue
        # cursor/1000 才是毫秒时间戳（cursor 本身 = 毫秒 * 1000 + 盐）；下面一律用毫秒
        hi, lo = prev_cursor, float(cur) / 1000
        # cursor 偶尔会给出离谱值（实测触发过 fromtimestamp 越界），越界就只信上一页
        y_hi, y_lo = _year(hi), _year(lo)
        if y_lo is None or not (2000 <= y_lo <= 2100):
            year, confident, win = (y_hi or 0), False, "?"
        else:
            mid = (hi + lo) / 2 if hi > lo else lo
            confident = y_hi == y_lo
            year = y_lo if confident else (_year(mid) or y_lo)
            win = f"{_fmt(lo, False)} ~ {_fmt(hi, False)}"
            prev_cursor = lo
        if not confident:
            ambiguous += 1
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
                "seq": len(order),                 # 0 = 最新收藏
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
            }
            order.append(aid)

    return [items[a] for a in order], ambiguous, len(files)


def main():
    args = sys.argv[1:]
    mode = args[0] if args else "import"
    if mode == "crawl":
        import douyin_recon
        run_dir = sorted((HERE / "douyin_recon").glob("collect_*"),
                         key=lambda p: p.name)[-1]
        print(f">>> 复用最近一轮爬取结果：{run_dir.name}（如需重爬，先手动跑 douyin_recon.py）")
    elif len(args) > 1:
        run_dir = Path(args[1])
    else:
        run_dir = sorted((HERE / "douyin_recon").glob("collect_*"),
                         key=lambda p: p.name)[-1]

    rows, ambiguous, nfiles = derive(run_dir)
    DATA.mkdir(exist_ok=True)
    out = DATA / "favorites.jsonl"
    with out.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    # 同时写一份 json：douyin_lib.py（生成网页那个）读的是 favorites.json，
    # 只写 jsonl 的话新收藏永远进不了网页 —— 这个不一致踩过一次，别退回去。
    (DATA / "favorites.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    years = {}
    conf = {}
    for r in rows:
        years[r["collect_year"]] = years.get(r["collect_year"], 0) + 1
        conf[r["collect_confident"]] = conf.get(r["collect_confident"], 0) + 1

    print(f"=== 源目录 {run_dir.name}（{nfiles} 个分页文件）")
    print(f"=== 条目 {len(rows)} 条 -> {out}")
    print(f"=== 跨年边界、年份待定的分页 {ambiguous} 个；条目侧：确定 {conf.get(True,0)} / 待定 {conf.get(False,0)}")
    print("\n收藏年份分布：")
    for y in sorted(years):
        print(f"   {y}: {years[y]:5} 条  {'#' * min(60, years[y] // 5)}")

    print("\n最早 3 条 / 最新 3 条：")
    for r in rows[:3] + rows[-3:]:
        print(f"   [{r['collect_year']}{'' if r['collect_confident'] else '?'}] seq{r['seq']:4} "
              f"收藏于 {r['collect_window']:<24} 发布 {r['publish']:<16} {r['author'][:10]:<12} {r['desc'][:34]}")


if __name__ == "__main__":
    main()
