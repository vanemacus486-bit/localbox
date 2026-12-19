"""把 favorites.json / likes.json 生成本地「Bridge」库：封面下载到本地 + 一个双击就能开的网页。

两个标签：**收藏**（一行四个、横版）和**喜欢**（一行八个、竖版）。两者同构：
都按"时间季"分批、都能搜、点开都跳抖音原站；区别只有列数、封面比例和批次上限。

设计与工程上的取舍，写在这免得以后自己都忘了为什么：

* 封面必须下载成本地文件。抖音的封面 URL 带签名（`x-expires`/`x-signature`），是租来的；
  存成本地小图之后，这个库跟抖音就没关系了 —— 断网能看、打开快、不会哪天集体裂图。
  代价是目录里多一个 covers/，不是严格意义的"单文件"。
* 数据必须内嵌进 html。file:// 页面对本地 json 的 fetch 会被 CORS 直接拒绝，
  想双击就能开，就只能把数据写进 html 里。代价是 html 会长到几 MB（喜欢动辄上万条）——
  **所以封面已经在本地的条目，不再往 html 里塞那条 500 字符的在线封面 URL**，
  只在缺封面时才回退到在线图。
* 页面**不存状态、不写文件**（用户明确否决过三轮）：只浏览、搜索、跳转、更新。
  不要往回加「留/待定/删」、筛选。
  **唯一例外是"读"**：`progress.png` / `stamp.png` 是**脚本写、页面只读**的两个暗号
  （更新的阶段/条数、库是否重建过），页面里没有任何落盘动作 —— 加进度显示别越过这条线。
* 外观**必须来自 skill**（用户要求）：`popular-web-designs` → `templates/superhuman.md`。
  用户还要深色，所以用的是那份规范的**深色面**：Mysteria `#1b1938` 作底、
  `rgba(255,255,255,.2)` 鬼影边框作容器、白 95%/80% 两级文本、Lavender Glow 唯一强调色。
  规范原文是"以白为主"，这里是**故意只用它的暗色一侧** —— 别当成漏读了。
* 硬约束：圆角只有 8px / 16px（禁胶囊）；不用阴影；强调色只有 #c9bb98；
  文字用黑白两档透明度，不用纯黑/纯白；正文字距 0，只在大字号收紧。
* 不引 Google Fonts（国内不通 + 要能断网看），所以规范里的 460/540 非标字重
  会被系统字体就近取整，这是已知降级。
* 「更新库」按钮走自定义协议 tiktokbridge: —— file:// 页面不能自己起进程，
  只能让 Windows 替它启动 更新收藏.cmd（注册在 HKCU\\Software\\Classes\\tiktokbridge）。

批次规则：先按时间季分；一季超过上限（收藏 80 / 喜欢 200）才切子批，且**最多 4 份**
（MAX_PARTS；2026-10-10 用户要求 —— 之前一季裂成 9 份、全库 138 个批次条，"点着太麻烦"）。
**顺序一律"新 -> 老"**：季序新→老，**季内也是新→老**（2026-10-10 修的：原来在末尾对整个列表
做一次 reverse，把季内也翻成老→新，于是 "2/2" 排在 "1/2" 前面、本季最新那片跑到最右边）。
时间导航是**一排三级**（2026-10-10）：年份 │ 季度 │ 这一季的批次，当前项跟着批次走，
点一下跳到那年 / 那季最新的一批（各带总数）；批次 `1/n` = 本季最新的一片，n 越大越老。
本季只有一批时（收藏页几乎都是）批次那组连分隔线一起收起，不留孤零零的一条。
不用下拉菜单（用户否决过）。

封面比例：收藏 16:9（原样不动），喜欢 3:4（抖音封面本身就是 3:4，一行六列时竖版才不裁画面）。
要改成统一，只需动 `--cols` / `--shot` 那几个 CSS 变量。

用法:
    venv\\Scripts\\python.exe douyin_lib.py              # 补封面 + 重建网页（增量）
    venv\\Scripts\\python.exe douyin_lib.py --no-covers  # 只重建网页（不补封面）
    venv\\Scripts\\python.exe douyin_lib.py --force     # 强制重建（数据没变也重灌 10MB）

增量：源 json / 本地封面 / HTML 模板 / 批上限都没变时，直接跳过封面下载与 10MB 重建，
不碰 stamp（开着的页面不会误刷新）。日常「点更新但没新条目」走这条，秒级空转。
指纹存 douyin_data/build_fingerprint.json；删掉它或加 --force 就强制重建。
"""
import argparse
import concurrent.futures as cf
import datetime
import hashlib
import json
import math
import re
import struct
import urllib.parse
import zlib
from pathlib import Path

from bridge_frontend import load_template

import bridge_progress as prog     # 进度图：更新时给页面报"跑到哪一步了"
import net_gate                    # 代理闸门：代理没起时时封面直连（CDN 直连可达）

HERE = Path(__file__).parent
from bridge_paths import DATA, CATEGORIES
COVERS = DATA / "covers"
FAILED_LOG = DATA / "covers_failed.json"   # 已知下不动的封面死链（别每次重建都重试）
OUT = DATA / "Bridge.html"
DATA_JS = DATA / "Bridge-data.js"   # 热更新载荷：页面原地换数据，不整页 reload
CATEGORIES_FILE = CATEGORIES  # 用户自定义分类规则（可选）
STAMP = DATA / "stamp.png"
LEGACY = ("我的收藏.html", "TikTokBridge.html")
FAV_CAP = 80
LIKE_CAP = 200
MAX_PARTS = 4          # 一个季度最多切几份（用户 2026-10-10：分片太多点着累）
RECYCLE = DATA / "recycle.json"      # 回收站账本：脚本/解析服务写，页面只读
BIN_CAP = 200                        # 回收站每批上限（跟喜欢的 cap 一致）
# 「分类」标签（2026-10-25）：从收藏 + 喜欢里**自动挑**出"看着色情点"的妹子内容，单独扔一栏
# 集中看。目前只需要一个总分类，不做细分；规则在 CATEGORIES / HOT_SCORE 里，
# 挑不准就改那两张表再重建（douyin_lib.py --force），不用碰数据。
HOT_CAP = 300                        # 分类每批上限（这个栏要密、要能一路滑）
# 抖音的 filter_reason → 人话。回收站卡片要写「为什么在这」；没收录的原样显示。
REASON_LABEL = {
    "manual": "手动移出",
    "status_self_see": "仅自己可见",
    "status_delete": "作者已删",
    "deleted": "已删除",
    "aweme_deleted": "已删除",
    "private": "已设为私密",
    "aweme_private": "已设为私密",
    "status_friend_see": "仅好友可见",
    "status_review": "审核中",
    "status_prohibit": "已被下架",
    "status_follow_see": "仅粉丝可见",
}
PROTOCOL = "tiktokbridge:update"


def next_build(out_path):
    """重建序号 —— 页面用"比我大就刷新"来判断，所以必须单调递增。

    别用时间戳：stamp.png 的宽高只能编码 400×400=16 万个取值（见 write_stamp），
    epoch 秒会被取模截断（实测取模后只剩 11437，比页面的 BUILD 小 40 万倍，
    于是永远不刷新）。计数器没这个问题，而且从旧页面接着数，换机器也不会倒退。
    """
    try:
        m = re.search(r"const BUILD = (\d+);", out_path.read_text(encoding="utf-8"))
        prev = int(m.group(1)) if m else 0
    except Exception:
        prev = 0
    # 旧方案写进去的是 epoch 秒（十万级），超出 PNG 能编码的 16 万会被截断 —— 遇到就重置
    if prev <= 0 or prev >= 159999:
        return 1
    return prev + 1


def write_stamp(value, path=STAMP):
    """写一个尺寸里藏着版本号的小 PNG —— 页面靠它知道"库更新了没有"。

    为什么不用 json/txt：`file://` 页面对本地文件的 fetch/XHR 会被 CORS 直接拒
    （Firefox 更狠，privacy.file_unique_origin 默认把每个文件当独立源）。但 **图片能加载**，
    而且 `img.naturalWidth/Height` 读得到。所以把版本号编码进宽高：

        w = 100 + v % 400 ,  h = 100 + (v // 400) % 400      （v = 重建时刻的 epoch 秒）

    页面把这个值跟自己内嵌的 BUILD 比，变了就 location.reload()。
    """
    w = 100 + value % 400
    h = 100 + (value // 400) % 400
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    path.write_bytes(png)

# 品牌标：薰衣草拱 + 白播放三角。深色页面上不能用实心深底托（会看不见），
# 所以托在"鬼影容器"上（白 5% 填充 + 白 20% 描边）。assets/Bridge.ico 是同一图形的实心版。
MARK_SVG = (
    '<svg viewBox="0 0 64 64" width="34" height="34" aria-hidden="true">'
    '<rect x="3" y="3" width="58" height="58" rx="14" fill="rgba(255,255,255,.05)" '
    'stroke="rgba(255,255,255,.2)" stroke-width="1.5"/>'
    '<path d="M14.7 41a17.3 17.3 0 0 1 34.6 0" fill="none" stroke="#c9bb98" '
    'stroke-width="5.1" stroke-linecap="round"/>'
    '<path d="M27.5 28.2V43.5L41 35.9Z" fill="#fff"/></svg>'
)
FAVICON = "data:image/svg+xml," + urllib.parse.quote(
    MARK_SVG.replace('width="34" height="34" ', ""), safe="")


def quarter_of(win):
    """时间窗口 '2026-07-01 ~ 2026-07-10' -> '2026Q3'；拿不到就 None。"""
    m = re.match(r"(\d{4})-(\d{2})", win or "")
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    return "{}Q{}".format(y, (mo - 1) // 3 + 1)


def split_even(n, cap, max_parts=MAX_PARTS):
    """把 n 条均分成不超 cap 的组，但**最多 max_parts 组**（组内可以超过 cap）。

    2026-10-10 用户要求：一个季度最多 4 份（"这么多点着太麻烦了"）——
    所以先按 cap 算理想段数，再封顶 max_parts，然后均分（不是整除成 cap + 剩下一点）。
    """
    if n <= cap:
        return [n]
    k = min((n + cap - 1) // cap, max_parts)
    base, extra = divmod(n, k)
    return [base + (1 if i < extra else 0) for i in range(k)]


def assign_batches(rows, cap):
    """给每条打上 batch 键，返回有序批次列表。

    **最新的季在最前**（用户要求时间从最近往之前走）；季内按 seq 升序（新 -> 老，
    跟抖音自己的顺序一致）。
    """
    for r in rows:
        r["q"] = quarter_of(r.get("window"))
    rows.sort(key=lambda r: ((r["q"] is None), r["q"] or "ZZZZ", r["seq"]))

    groups, cur, label = [], [], None
    for r in rows:
        key = r["q"] or "时间未知"
        if key != label:
            if cur:
                groups.append((label, cur))
            label, cur = key, []
        cur.append(r)
    if cur:
        groups.append((label, cur))

    # 季：新 -> 老（季内保持 seq 升序 = 新 -> 老）。
    # 2026-10-10 修：原来是在最后对整个 ordered 做一次 reverse，结果**季内也被翻成"老 -> 新"**，
    # 于是本季最新那片跑到最右、还会看到 "2/2" 排在 "1/2" 前面。现在季序和季内序统一成
    # "新 -> 老"，分片编号就自然是 1/9（最新）→ 9/9（最老）递增。
    groups.reverse()
    ordered = []
    for label, group in groups:
        sizes = split_even(len(group), cap)
        i = 0
        for j, size in enumerate(sizes, 1):
            part = group[i:i + size]
            i += size
            # 结构化的批次元数据：页面靠 q/part/parts 建「年份 → 季度 → 批次」两级导航，
            # 不去解析 name 字符串（name 只给日志和兜底用）。
            # part 编号口径：**1 = 该季最新的一片**（季内按 seq 升序切，新 -> 老）
            name = label if len(sizes) == 1 else "{} · {}/{}".format(label, j, len(sizes))
            ordered.append({"name": name, "q": label, "part": j, "parts": len(sizes),
                            "count": len(part), "items": part})
    for b in ordered:
        for r in b["items"]:
            r["batch"] = b["name"]
    return ordered


def fingerprint():
    """源数据 + 封面就绪度 + 模板 + 批上限 + 分类规则 的指纹。都没变就跳过 10MB 重建。

    只比这些就够：favorites.json / likes.json / recycle.json / exclude.json 的内容、
    本地封面张数、完整 HTML 模板内容、四个批上限 + 分类规则表 + categories.json。
    任何一项变了 → 页面内容会变 → 重灌。
    """
    h = hashlib.sha1()
    EXC = DATA / "exclude.json"          # 分类「移出」账本：动了就得重建，不然卡片不会消失
    for p in (DATA / "favorites.json", DATA / "likes.json", RECYCLE, EXC):
        h.update(p.read_bytes() if p.exists() else b"")
    ncov = sum(1 for p in COVERS.iterdir() if p.is_file()) if COVERS.exists() else 0
    h.update(("%d|%d|%d|%d" % (ncov, FAV_CAP, LIKE_CAP, BIN_CAP)).encode())
    h.update(HTML.encode("utf-8"))
    h.update(("%d|%s" % (HOT_CAP, "|".join(CAT_LABELS.values()))).encode())   # 改分类规则也要重建
    # categories.json（用户自定义分类）：存在与否、内容改了都得重建
    if CATEGORIES_FILE.exists():
        h.update(CATEGORIES_FILE.read_bytes())
    else:
        h.update(b"no-categories.json")
    return h.hexdigest()


FINGER = DATA / "build_fingerprint.json"


def maybe_skip(force=False):
    """Bridge.html 已在、指纹没变、没强制 → 跳过重建（不碰 stamp，页面不刷）。"""
    if force or not OUT.exists() or not DATA_JS.exists():
        return False
    fp = fingerprint()
    try:
        if json.loads(FINGER.read_text(encoding="utf-8")) == fp:
            return True
    except Exception:
        pass
    return False


def media_fields(row):
    """Keep exact milliseconds; never turn missing/invalid metadata into short video."""
    non_video = {"image", "album", "live", "photo", "图文", "图集", "实况"}
    kinds = [str(row.get(k) or "").lower() for k in ("media_kind", "kind", "media_type")]
    image_info = row.get("image_post_info")
    images = row.get("images")
    explicit_non_video = (
        any(k in non_video for k in kinds)
        or str(row.get("aweme_type")) == "68"
        or (isinstance(images, list) and bool(images))
        or (isinstance(image_info, dict) and bool(image_info.get("images")))
        or row.get("is_live") is True or row.get("is_live_photo") is True
        or row.get("is_image") is True
    )
    ms = row.get("duration_ms")
    if (isinstance(ms, bool) or not isinstance(ms, (int, float))
            or not math.isfinite(ms) or ms <= 0):
        ms = None
    media_kind = next((k for k in kinds if k in non_video), "image") if explicit_non_video else (
        "video" if "video" in kinds else "unknown")
    return {"duration_ms": ms, "media_kind": media_kind,
            "dur": int(ms / 1000) if ms is not None and not explicit_non_video else 0}


def load_rows(path, kind):
    """读一份库（收藏 / 喜欢），统一成同一套字段给网页用。"""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print("!! 读不了 {}: {}".format(path.name, e))
        return []
    rows = []
    for i, r in enumerate(raw):
        aid = str(r.get("aweme_id") or "")
        if not aid:
            continue
        win = r.get("collect_window" if kind == "fav" else "like_window") or "?"
        rows.append({
            "aweme_id": aid,
            "seq": r.get("seq") if isinstance(r.get("seq"), int) else i,
            "desc": (r.get("desc") or "")[:160],
            "author": r.get("author") or "",
            # 2026-11-06 作者模式的**身份键**：按名字认人会把同一个人拆成两个池子
            # （精确名字比 uid 少 125 个作者），所以名字只做显示，认人靠这串数字。
            "author_uid": str(r.get("author_uid") or ""),
            "publish": (r.get("publish") or "")[:16],
            "digg": r.get("digg"),
            **media_fields(r),   # Exact milliseconds for filtering; seconds only for display.
            "url": r.get("url") or "https://www.douyin.com/video/{}".format(aid),
            "cover": r.get("cover") or "",
            "window": win,
            "q": quarter_of(win) or "时间未知",
        })
    rows.sort(key=lambda r: r["seq"])
    return rows


def cover_file(aid):
    from bridge_security import cover_path
    return cover_path(COVERS, aid)


# ---------------- 「分类」：从收藏 + 喜欢里自动挑妹子 / 舞蹈 / 瑜伽那类 ----------------
# 用户 2026-10-25：「加一个分类列表，不需要真的各种分类，就是把各种妹子、跳舞啊、瑜伽啊，
# 乱七八糟看着色情点的内容扔进去，方便集中观看」。
# 所以这是一栏**收藏夹之外的重看池**：规则挑，不手选；挑得不准改这两张表就行（指纹会跟着变，
# 重建一次就生效）。标签（#）权重最高，文案其次，作者名最后 —— 妹子的视频文案常常只写
# 「日常」「记录」，真正说明内容的是标签。
# 命中标签记进 `hit`（页面上的 chip，点一下进搜索，等于再收窄一层）。
CATEGORIES = [
    ("hot", "分类", {
        "label": "分类",
        # 妹子 / 美女 / 颜值 / 身材 / 穿搭：命中最强（这一组是"主轴"，没有它整条不入）
        "tags": [
            "甜妹", "美女", "小姐姐", "颜值", "身材", "好身材", "美女日常", "美少女", "氛围感美女",
            "辣妹", "纯欲", "又纯又欲", "性感", "撩人", "美腿", "长腿", "大长腿", "露腿", "腿控",
            "真空", "吊带", "紧身", "抹胸", "热裤", "短裙", "瑜伽裤", "包臀", "黑丝", "丝袜",
            "情头", "回头率", "五官", "素颜", "侧颜", "锁骨", "好身材养成", "出片", "氛围美女",
            "动感", "气质", "甜酷", "微胖", "热舞", "辣妹穿搭", "泳装", "比基尼", "露背", "露脐",
            "腰精", "小腰精", "腰臀比", "马甲线", "蜜桃臀", "翘臀", "腰线", "宽肩", "直角肩",
            "裙子", "裙装", "ootd", "穿搭", "换装", "试穿", "女大", "女生", "女孩", "御姐", "学姐",
            "闺蜜", "老婆", "女神", "凹凸", "长腿", "美腿",
        ],
        # 文案里的弱信号：只值 1 分，单独凑不齐门槛（防止「气质」「穿搭」这类泛词满天飞）
        "kw": [
            "擦边", "纯欲", "性感", "辣妹", "甜妹", "美女", "小姐姐", "颜值", "身材", "好身材",
            "露腿", "大长腿", "长腿", "美腿", "黑丝", "丝袜", "吊带", "紧身", "抹胸",
            "比基尼", "泳装", "瑜伽裤", "包臀", "短裙", "热裤", "真空", "锁骨", "回头率",
            "撩人", "氛围感", "试穿", "气质", "白月光", "老婆", "好看", "跳舞的女孩", "律动",
        ],
        # 舞蹈类：跳舞本身就是这一栏的主角（但要配妹子信号才进来）
        "dance": [
            "舞蹈", "跳舞", "手势舞", "卡点舞", "扭一扭", "慢摇", "浅跳一下", "舞", "编舞", "爵士",
            "韩舞", "女团舞", "宅舞", "翻跳", "变装舞", "蹦迪", "disco", "dance", "twerk", "kpop",
            "抖音潮流舞蹈地图", "一学就会系列", "卡点", "摇", "律动", "辣舞", "热舞",
        ],
        # 瑜伽 / 普拉提 / 体态：用户点名的第二类。**故意不收「健身」大词** ——
        # 实测「健身」一条就能把一堆肌肉男、哑铃、增肌语录拉进来（那不是他要的）；
        # 只要带了妹子/颜值/身材信号，`#健身` 本身仍会经由 tags 里那几条进来。
        "fit": [
            "瑜伽", "普拉提", "pilates", "yoga", "拉伸", "身材管理", "体态", "塑形", "瘦身",
            "体态矫正", "开肩", "比基尼身材", "舞蹈生", "练舞", "练腰", "练臀",
        ],
        # 带这些词的一律不要：孩子 / 运动比赛 / 段子 / 知识 / 搞笑 —— 这些正是"看着像，其实不是"的噪声
        "neg": [
            "儿子", "女儿", "宝宝", "萌娃", "生女儿", "骗你生", "孕期", "宝妈", "亲子", "带娃",
            "小学", "初中", "高中生", "儿童", "早教", "幼儿园", "萌宠", "猫", "狗",
            "足球", "篮球", "中长跑", "马拉松", "田径", "体育生", "拳击", "跑酷", "滑板", "健身器材",
            "游戏", "我的世界", "steam", "荒野大镖客", "单机", "解说", "教程", "干货", "科普",
            "编程", "人工智能", "程序员", "高考", "考研", "英语", "历史", "哲学", "搞笑", "沙雕",
            "抽象", "段子", "脱口秀", "电影", "美剧", "动漫", "二次元", "混剪", "游戏日常",
            # 泛词防噪声：男士穿搭 / 舞蹈队 / 搏击教学 这类会靠"女孩""腿""舞"混进来
            "男士", "男装", "男模", "男舞", "男团", "搏击", "散打", "拳馆", "教学", "舞蹈队", "花絮",
            "相亲", "求婚", "婚礼", "婆婆", "老公", "男友", "男朋友", "女朋友", "陪玩",
            "AI绘画", "ai绘画", "比赛现场", "国标", "拉丁",
        ],
        "w_tag": 3, "w_kw": 0, "w_dance": 2, "w_fit": 1, "min": 3,
        "why": "必须带妹子/颜值/身材信号（标签 3 分或文案 1 分）；再按 舞蹈 2 分 · 瑜伽/健身 1 分 加分，<3 分不收；带否定词的一律不要",
        # 内置默认：cap 跟 HOT_CAP 一致（用户改 cap 请走 categories.json）
        "cap": 300,
    }),
]
_BUILTIN_RULES = list(CATEGORIES)             # 内置规则的快照（合并前）
CAT_LABELS = {k: lab for k, lab, _v in CATEGORIES}
CAT_HINT = {k: v["why"] for k, _lab, v in CATEGORIES}
CAT_ORDER = [k for k, _lab, _v in CATEGORIES]
_BUILTIN_CATS = [k for k, _lab, _v in CATEGORIES]   # 内置分类的 key（合并前的快照）


def load_categories(path=None):
    """合并内置 CATEGORIES 与 categories.json（用户自定义规则）。

    - categories.json 不存在 → 原样用内置 CATEGORIES。
    - categories.json 存在 → 按 id 合并：
        * 内置 hot 规则保留（除非 JSON 里也定义了同 id 的 hot，则用 JSON 覆盖）。
        * JSON 里的新分类追加到列表末尾。
        * 每个分类对象缺失的字段补默认值：tags/kw/dance/fit/neg 缺省 = 空表；
          w_tag=3, w_kw=0, w_dance=2, w_fit=1, min=3, author_score=1, cap=300。
          **注意：被覆盖的内置分类（如 hot）也按这条走 —— 缺的字段补空表/默认权重，
          不继承内置的完整词表**（内置那份词表原样留在 categories.json 里，想全量自定义就整段改）。
    `path`：规则文件路径，默认 categories.json。页面「规则」面板（bridge_categories.py）
    与测试都指到自己的文件上，互不影响。
    返回新列表（不修改内置 CATEGORIES），元素为 (key, label, rule_dict)。
    """
    src = Path(path) if path else CATEGORIES_FILE
    builtins = {k: (k, lab, dict(v)) for k, lab, v in _BUILTIN_RULES}
    try:
        raw = json.loads(src.read_text(encoding="utf-8"))
        user_cats = raw.get("categories", [])
    except Exception:
        user_cats = []

    merged = {}
    # 1) 内置全部放进来（key → entry）
    for key, entry in builtins.items():
        merged[key] = entry
    # 2) 用户分类按 id 合并；同 id 覆盖内置，新 id 追加
    for c in user_cats:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        cid = str(c["id"]).strip()
        if not cid or cid.startswith("_"):
            continue
        defaults = {"tags": [], "kw": [], "dance": [], "fit": [], "neg": [],
                    "w_tag": 3, "w_kw": 0, "w_dance": 2, "w_fit": 1,
                    "min": 3, "author_score": 1, "cap": 300}
        rule = dict(defaults)
        for field in defaults:
            if field in c and c[field] is not None:
                rule[field] = c[field]
        rule["hint"] = c.get("hint", "")
        rule["label"] = c.get("label", cid)
        rule["cap"] = int(c.get("cap", 300))
        merged[cid] = (cid, rule["label"], rule)

    # 保持内置在前、用户新增在后；内置里被用户覆盖的按内置位置
    result = []
    seen = set()
    for key in _BUILTIN_CATS:
        result.append(merged[key])
        seen.add(key)
    for key, entry in merged.items():
        if key not in seen:
            result.append(entry)
    return result


# 加载（模块级，build_categories 之前执行一次）
_loaded_cats = load_categories()
CATEGORIES = _loaded_cats                      # 覆盖内置，后面所有引用都用合并后的
CAT_LABELS = {k: lab for k, lab, _v in CATEGORIES}
CAT_HINT = {k: v.get("hint", "") for k, _lab, v in CATEGORIES}
CAT_ORDER = [k for k, _lab, _v in CATEGORIES]


def _cat_hits(rows, rule):
    """给每条打上分类命中（原地打 `cat`/`hit`），返回命中的行（顺序已排好）。

    打分口径（2026-10-25 定）：**必须有"妹子信号"**，舞蹈 / 瑜伽只是加分项。
    最初按总分算，结果 `#健身` 一个人就能把一堆肌肉男、哑铃、增肌语录拉进来 ——
    所以现在把 `tags`（妹子/颜值/身材/穿搭）当主轴，`dance`/`fit` 只是加权，
    `kw` 是文案里的弱信号（单独 1 分，凑不齐门槛）。

    * **子串**匹配（`甜妹` 命中 `#甜妹`，`舞蹈生`、`辣妹穿搭` 也一起进）—— 宁多勿漏，
      反正是给自己看的重看池，漏了要重翻 2 万条。
    * 否定词命中 → 直接扔（`健身的甜妹` 这种仍然留着：它有妹子信号）。
    * 作者名只加 1 分，不单独成事（`爱跳舞的欣怡` 这类能进来，`XX健身` 这类不会）。
    """
    tags = [t.lower() for t in rule["tags"]]
    kws = [t.lower() for t in rule["kw"]]
    dncs = [t.lower() for t in rule["dance"]]
    fits = [t.lower() for t in rule["fit"]]
    negs = [t.lower() for t in rule["neg"]]
    out = []
    for r in rows:
        desc = (r.get("desc") or "").lower()
        author = (r.get("author") or "").lower()
        hits, score, girl = [], 0, False
        for t in tags:
            if t in desc:
                score += rule["w_tag"]
                girl = True
                hits.append(t)
        for t in kws:
            if t not in desc or t in hits:          # 同一段词不重复计
                continue
            score += rule["w_kw"]
            girl = True                              # 文案里的弱信号也算"有妹子"
            hits.append(t)
        for t in dncs:
            if t in desc and t not in hits:
                score += rule["w_dance"]
                hits.append(t)
        for t in fits:
            if t in desc and t not in hits:
                score += rule["w_fit"]
                hits.append(t)
        if any(t in author for t in tags + kws + dncs + fits):
            score += rule.get("author_score", 1)
        if not girl or score < rule["min"]:
            continue
        if any(t in desc for t in negs):
            continue
        # 文案里就写着妹子/舞蹈的排前面；其次按分数、再按新鲜度
        strong = any(t in desc for t in tags + dncs)
        r["hit"] = hits[:5]                          # 页面 chip 只留前 5 个，别把卡片撑爆
        r["cat"] = rule["label"]
        out.append(((-1 if strong else 0), -score, r.get("seq", 0), r))
    out.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in out]


def build_categories(fav, like):
    """按 CATEGORIES 从收藏 + 喜欢里挑出分类行；**不动**原列表（分类是一条视频的"另一次出现"）。

    同一个视频可能既收藏又喜欢（`sources` 记来源，页面元信息行写出来）。
    `window` 用发布月份（`time_window` 字段）而不是收藏/喜欢窗口 —— 分类是一个重看池，
    按"什么时候发的"排更顺眼，也不会因为收藏窗口跨季把同一题材撕成两拨。
    """
    by_id, order = {}, []
    for rows, src in ((fav, "收藏"), (like, "喜欢")):
        for r in rows:
            aid = r["aweme_id"]
            if aid in by_id:
                by_id[aid]["srcs"].append(src)
                continue
            row = dict(r)
            t = (r.get("publish") or "").replace(" ", "-")
            row["time_window"] = (t[:7] + "-01 ~ " + t[:7] + "-31") if len(t) >= 7 else "时间未知"
            row["srcs"] = [src]
            by_id[aid] = row
            order.append(aid)
    base = [by_id[a] for a in order]
    bins = {}
    try:
        import bridge_exclude
    except Exception:
        bridge_exclude = None
    for key, _label, rule in CATEGORIES:
        rows = base
        # 每个分类 key 各自摘掉自己账本里「移出」过的 id（exclude.json 按 tab 分账本，
        # 一条视频移出「舞蹈」分类不影响它还在「hot」分类里）
        if bridge_exclude is not None:
            try:
                gone = bridge_exclude.ids(key)
                if gone:
                    rows = [r for r in rows if r["aweme_id"] not in gone]
                    print("分类「{}」排除表：移出 {} 条（douyin_data/exclude.json），池子 {} → {}".format(
                        key, len(gone), len(base), len(rows)))
            except Exception as _e:
                print("!! exclude.json（{}）读不了（当作没移出过）: {}".format(key, _e))
        picked = _cat_hits(rows, rule)
        for r in picked:
            r["sources"] = "+".join(r["srcs"])
        bins[key] = picked
        print("分类「{}」命中 {} 条（收藏+喜欢共 {} 条里挑）".format(
            rule["label"], len(picked), len(base)))
    return bins


def load_recycle():
    """读回收站账本 `{aweme_id: {at, ts, reason, msg, src}}`。

    谁写它：`play_resolve.py` 的 `/resolve` 碰到 `gone`（已删/转私密）就记一笔
    （见 `bridge_play.record_gone`）—— 被动积累，**零额外请求**。
    谁读它：这里。页面永远不碰它（页面一个文件都不写）。
    """
    if not RECYCLE.exists():
        return {}
    try:
        d = json.loads(RECYCLE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception as e:
        print("!! recycle.json 读不了（当作空）: {}".format(e))
        return {}


def move_to_bin(fav, like):
    """把回收站里的条目**从收藏/喜欢里摘出来**，返回回收站的行。

    行沿用原条目（封面/文案/作者/抖音链接都在，本地封面也不删）——所以回收站里照样是
    一张能看的卡片，只是点它不再走页内播放（那边已经确认放不出来了，见页面的 openVideo）。

    两个要点：
    * **按 id 去重**：同一条既可能被收藏又被喜欢（实测有），两边都摘就会在回收站里出现两张
      同一视频的卡（踩过：账本 2 条却长出 3 行）——所以最后按 id 合成一行，来源写成
      「原收藏+喜欢」。
    * 排序用**回收时间**（新的在前）：`seq` 取负的时间戳，正好顺着 assign_batches 的升序。
    """
    rec = load_recycle()
    if not rec:
        return []
    picked = {}
    for rows, src in ((fav, "收藏"), (like, "喜欢")):
        keep = []
        for r in rows:
            if r["aweme_id"] in rec:
                picked.setdefault(r["aweme_id"], {"row": r, "srcs": []})["srcs"].append(src)
            else:
                keep.append(r)
        rows[:] = keep                             # 就地清空：调用方手上的 fav/like 已经不含它们
    out = []
    for aid, p in picked.items():
        r, srcs = p["row"], p["srcs"]
        e = rec.get(aid) or {}
        day = (e.get("at") or "")[:10] or "时间未知"
        raw = e.get("reason") or ""
        why = REASON_LABEL.get(raw, raw or "放不出来")
        # window 必须以日期开头：quarter_of() 靠它算季度（年份/季度导航照旧能用）
        r["window"] = "{} · {}（原{}）".format(day, why, "+".join(srcs))
        r["tag"] = why                             # 卡片角标：收藏/喜欢用季度，回收站用「为什么在这」
        r["seq"] = -int(e.get("ts") or 0)          # 回收时间：新的在前
        out.append(r)
    out.sort(key=lambda r: r["seq"])
    return out


def fetch_covers(rows, workers=6):
    from curl_cffi import requests
    import time as _time

    COVERS.mkdir(parents=True, exist_ok=True)
    # 已知下不动的死链（封面 URL 带签名、过期后永远 404）：记下来就别每次重建都重试，
    # 否则每次更新都白等 20 秒 + 白发 20 个请求。删掉 covers_failed.json 可强制重试。
    try:
        known_bad = json.loads(FAILED_LOG.read_text(encoding="utf-8")) if FAILED_LOG.exists() else {}
    except Exception:
        known_bad = {}
    todo = [r for r in rows if r["cover"] and
            (not cover_file(r["aweme_id"]).exists() or cover_file(r["aweme_id"]).stat().st_size == 0)
            and r["aweme_id"] not in known_bad]
    skipped = sum(1 for r in rows if r["cover"] and r["aweme_id"] in known_bad
                  and not cover_file(r["aweme_id"]).exists())
    have0 = len(rows) - len(todo) - skipped
    print("封面: {} 张已有，{} 张要下，{} 张已知死链跳过".format(have0, len(todo), skipped))
    # 页面进度：补封面按**百分比**报（全量 2 万多张，条数会超出进度图能编码的范围）。
    total_rows = max(1, len(rows))
    prog.set_stage(prog.STAGE_REBUILD, round(100 * have0 / total_rows))
    bad = {}

    def one(r):
        # 2026-10-09 实测：几百次并发解析后本机 DNS 会瞬时抖动（Could not resolve host），
        # 三次背靠背重试会一起失败 → 间隔要拉开（0/1.5/4 秒）。
        p = cover_file(r["aweme_id"])
        err = "?"
        for sl in (0, 1.5, 4.0):
            if sl:
                _time.sleep(sl)
            try:
                from bridge_security import download_cover
                from cover_optimize import store_cover_download
                content = download_cover(requests.get, r["cover"], impersonate="chrome",
                                         timeout=25, proxies=net_gate.curl_proxies())
                store_cover_download(p, content)
                return None
            except Exception as e:
                err = "{} {}".format(type(e).__name__, e)
        return "{} {}".format(r["aweme_id"], err)

    def run(batch, label=""):
        if not batch:
            return
        with cf.ThreadPoolExecutor(workers) as ex:
            for i, res in enumerate(ex.map(one, batch), 1):
                if res:
                    bad[res.split()[0]] = res
                if i % 20 == 0:
                    # 页面进度：补封面（百分比）
                    prog.set_stage(prog.STAGE_REBUILD,
                                   round(100 * (have0 + i) / total_rows))
                if i % 100 == 0:
                    print("  ... {}/{}{}".format(i, len(batch), label), flush=True)

    run(todo)
    # 首轮因 DNS/网络抖动整批失败是常态：隔 20 秒把失败的原样再来一遍（已下好的会被 todo 过滤掉）。
    if bad:
        retry = [r for r in todo if r["aweme_id"] in bad]
        print(">>> 首轮失败 {} 张，隔 20 秒重试一遍…".format(len(retry)), flush=True)
        bad.clear()
        _time.sleep(20)
        run(retry, "（重试）")
    have = sum(1 for r in rows if cover_file(r["aweme_id"]).exists())
    print("封面就绪 {}/{}".format(have, len(rows)))
    if bad:
        print("失败 {} 张（已记进 covers_failed.json，下次不再重试；网页自动回退在线封面）:"
              .format(len(bad)))
        for b in list(bad.values())[:10]:
            print("  ", b)
    # 只增不减：曾经成功的 id 从缓存里剔除（万一以后换 URL 能下），新的失败补进去
    known_bad = {k: v for k, v in known_bad.items()
                 if not cover_file(k).exists()}
    known_bad.update(bad)
    try:
        FAILED_LOG.write_text(json.dumps(known_bad, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    except Exception:
        pass
    return list(bad.values())


HTML = load_template()


def shell_version(template):
    """「壳」版本：模板里已经内联了 CSS/JS，所以它变 = 页面代码变了。

    数据（DATA/BATCHES/CATS）是占位符注入的，不影响这个值。页面拿它跟
    Bridge-data.js 里的 shell 对比：一样就原地换数据，不一样才整页重载。
    """
    return hashlib.sha1(template.encode("utf-8")).hexdigest()[:12]


SHELL = shell_version(HTML)


def _publish_text(path, text):
    """Readers see the old file or the complete new one, including during a rule rebuild."""
    import tempfile
    import time
    stream = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '.', suffix='.tmp', delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(text)
        for attempt in range(8):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                # Windows readers can temporarily hold a file without delete sharing.
                if attempt == 7:
                    raise
                time.sleep(.025 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-covers", action="store_true")
    ap.add_argument("--max", type=int, default=FAV_CAP, help="收藏每批上限")
    ap.add_argument("--max-like", type=int, default=LIKE_CAP, help="喜欢每批上限")
    ap.add_argument("--force", action="store_true",
                    help="强制重建（忽略指纹，数据没变也重灌 10MB）")
    args = ap.parse_args()
    from bridge_private import prepare_local
    prepare_local(HERE)

    fav = load_rows(DATA / "favorites.json", "fav")
    like = load_rows(DATA / "likes.json", "like")
    binrows = move_to_bin(fav, like)          # 回收站里的条目从两份数据里摘出来
    prog.set_stage(prog.STAGE_REBUILD, 0)      # 页面进度：进入"补封面 + 重建"阶段
    print("载入：收藏 {} 条 / 喜欢 {} 条 / 回收站 {} 条".format(len(fav), len(like), len(binrows)))
    # Empty installations render the same native page and enter the account guide.

    # 增量：源 json、封面、模板、批上限都没变 → 跳过封面下载与 10MB 重建
    # （不碰 stamp，开着的页面也不会误刷新）。日常「点更新但没新条目」走这条，
    # 秒级空转。--force 或 --no-covers 不享受这个跳过。
    if not args.no_covers and not args.force and maybe_skip():
        print("指纹未变：跳过重建（Bridge.html 与 stamp.png 都保持不动）")
        prog.clear()          # 页面看到 stage 0 = 这轮更新收工（没新东西）
        return

    # 分类（2026-10-25）：在回收站摘过之后挑 —— 回收站里"已确认放不出来"的别再出现在分类页。
    # 只读引用，不动 fav/like；封面和 fav/like 共用 covers/（同一个 aweme_id 一张图）。
    cats = build_categories(fav, like)
    # 每个分类各存一份 DATA / BATCH_META（key = cat_key）；顶栏「分类」的计数取 hot 那份
    cat_rows = [r for k in CAT_ORDER for r in cats.get(k, [])]

    if not args.no_covers:
        fetch_covers(fav + like + binrows + cat_rows)

    # 封面已在本地的，不再把在线 URL 塞进 html（喜欢上万条时这一步省很多体积）
    stripped = 0
    for r in fav + like + binrows + cat_rows:
        if r["cover"] and cover_file(r["aweme_id"]).exists():
            r["cover"] = ""
            stripped += 1

    fav_batches = assign_batches(fav, args.max)
    like_batches = assign_batches(like, args.max_like)
    bin_batches = assign_batches(binrows, BIN_CAP) if binrows else []
    # 分类用自己的时间窗口（发布月）分季分批 —— 见 build_categories 的说明
    # 每个分类可用 categories.json 里的 cap 字段自定义批次上限，默认 HOT_CAP=300
    _cat_caps = {k: (dict(v) if isinstance(v, dict) else {}).get("cap", HOT_CAP)
                 for k, _lab, v in CATEGORIES}
    cat_batches = {k: (assign_batches(cats[k], _cat_caps.get(k, HOT_CAP)) if cats.get(k) else [])
                   for k in CAT_ORDER}

    def _meta(batches):
        """页面建「年份 → 季度 → 批次」两级导航要的元数据；顺序就是新 -> 老，照抄即可。"""
        return [{"name": b["name"], "q": b["q"], "part": b["part"], "parts": b["parts"],
                 "count": b["count"], "ids": [x["aweme_id"] for x in b["items"]]}
                for b in batches]

    meta = {"fav": _meta(fav_batches), "like": _meta(like_batches), "bin": _meta(bin_batches)}
    meta.update({k: _meta(b) for k, b in cat_batches.items()})   # hot: 分类那一栏的批次
    stamps = [p.stat().st_mtime for p in (DATA / "favorites.json", DATA / "likes.json") if p.exists()]
    snapshot = datetime.datetime.fromtimestamp(max(stamps) if stamps else datetime.datetime.now().timestamp()).strftime("%Y-%m-%d %H:%M")
    build = next_build(OUT)              # 自增序号（不是时间戳，见 next_build 的注释）

    data = {"fav": fav, "like": like, "bin": binrows}
    # 每个分类 key 各一份数据（同一条视频可能命中多个分类，重复出现是正常的）
    data.update(cats)                    # hot / dance_only / ... 分类行（封面 URL 上面已统一剥过）
    cat_info = {k: {"label": CAT_LABELS[k], "hint": CAT_HINT[k],
                    "count": len(cats.get(k) or []),
                    # 内置分类（代码里 CATEGORIES 自带的那几个）在页面上不给删 —— 删了也会被合并回来；
                    # 页面「分类」行右侧的「规则」按钮改的就是 categories.json（见 bridge_categories.py）
                    "builtin": k in _BUILTIN_CATS}
                   for k in CAT_ORDER}
    # 顶栏「分类」的计数：取第一个分类 key（hot）那份
    if CAT_ORDER:
        data["hot"] = cats.get(CAT_ORDER[0], [])
        meta["hot"] = _meta(cat_batches.get(CAT_ORDER[0], []))

    from bridge_security import html_json, render_page
    # 热更新载荷：页面看到 stamp 变了只加载这个小脚本，把 DATA/IDX/BATCHES 就地换掉，
    # 不再整页 reload。先写它再写页面 —— 页面写失败时 stamp 不动，页面不会去加载半份数据。
    payload = {"build": build, "shell": SHELL, "snapshot": snapshot,
               "data": data, "batches": meta, "cats": cat_info}
    _publish_text(DATA_JS, "window.__BRIDGE_DATA=" + html_json(payload) + ";\n")
    html = render_page(HTML, data=data, batches=meta, cats=cat_info,
                       protocol=PROTOCOL, build=build, snapshot=snapshot,
                       favicon=FAVICON, mark=MARK_SVG, shell=SHELL)
    _publish_text(OUT, html)
    write_stamp(build)                   # 只在这时候动 stamp：页面靠它判断"该刷新了"
    try:
        FINGER.write_text(json.dumps(fingerprint()), encoding="utf-8")
    except Exception:
        pass

    for name in LEGACY:                  # 旧名字，挪走而不是删
        old = DATA / name
        if old.exists():
            (HERE / ".removed").mkdir(exist_ok=True)
            old.replace(HERE / ".removed" / name)
            print("旧页面已挪到 .removed/{}".format(name))

    print("封面 URL 内嵌省略 {} 条（已本地化）".format(stripped))
    for label, batches in ([("收藏", fav_batches), ("喜欢", like_batches), ("回收站", bin_batches)]
                            + [(CAT_LABELS[k], cat_batches[k]) for k in CAT_ORDER]):
        if not batches and label == "回收站":
            print("回收站 0 条 —— 放不出来的视频会在你播放时被自动记进来（recycle.json）")
            continue
        head = batches[:3] + (batches[-1:] if len(batches) > 3 else [])
        print("{} 批次 {} 个（新 -> 老）: {}".format(
            label, len(batches),
            " | ".join("{} {} 条".format(b["name"], len(b["items"])) for b in head)))
    print("-> {}  ({:.1f} MB)".format(OUT, OUT.stat().st_size / 1024 / 1024))
    print("双击打开: {}".format(OUT))
    prog.clear()          # 收工：页面顶栏的进度条知道自己该消失了


if __name__ == "__main__":
    main()