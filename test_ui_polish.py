# -*- coding: utf-8 -*-
"""UI/UX 优化验收（apply_ui_polish.py 的产物）。

A 段（不依赖播放）：
  焦点轻路径 —— 落点与参考实现逐格对比 / 永远只有一张带焦点 / DOM 不重建 / 20 连按耗时
  卡片信息 —— 时长·图文角标 / 标题 line-clamp / 焦点描边
  导航状态 —— 滚动位置记忆 / 每标签搜索词 / 搜索态批导航禁用 / 清空 ✕ / 搜空态
  头部 —— 吸顶只剩工具栏 + 导航（品牌行滚走）
  无障碍 —— role/aria-label/aria-hidden
B 段（需解析服务）：点画面暂停、复制链接、Shift+O 去抖音

用法：venv\\Scripts\\python.exe test_ui_polish.py
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import launch

PAGE = Path(__file__).resolve().parent / "douyin_data" / "Bridge.html"
RESOLVER = "http://127.0.0.1:9021"
SHOT = Path.home() / "AppData" / "Local" / "hermes" / "cache" / "scratch" / "ui_polish"

fails = []


def ck(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  <- " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


def resolver_up():
    try:
        with urllib.request.urlopen(RESOLVER + "/ping", timeout=2) as r:
            return json.load(r).get("ok") is True
    except Exception:
        return False


SHOT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as pw:
    b = launch(pw, headless=True)
    pg = b.new_page(viewport={"width": 1536, "height": 864})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(PAGE.as_uri())
    pg.wait_for_load_state("load")
    time.sleep(0.9)

    print("\n== A1. 焦点移动：轻路径（落点 / 唯一性 / DOM 不重建 / 速度）==")
    r = pg.evaluate("""() => {
      document.querySelector("#tabs .tab[data-tab='like']").click();
      const sizes = BATCHES.like.map(b => b.items.length);
      setBatch(sizes.indexOf(Math.max(...sizes)));
      const nCards = document.querySelectorAll('#grid .card').length;
      const card0 = document.querySelector('#grid .card');
      const list = visible();
      // 参考实现：旧 move() 的落点算法（纯计算，不动状态）
      const ref = () => {
        let i = list.findIndex(d => d.aweme_id === ST.like.focus);
        i = i < 0 ? 0 : Math.min(list.length - 1, Math.max(0, i + 1));
        return list[i].aweme_id;
      };
      const bad = [];
      focusFirst();
      // 前 20 步逐格对比（每步先算「应该是谁」再走）
      for (let i = 0; i < 20; i++) {
        const want = ref();
        move(1);
        if (ST.like.focus !== want) bad.push('第' + i + '步落点不符 ' + ST.like.focus + ' != ' + want);
        const f = document.querySelectorAll('#grid .card.focus');
        if (f.length !== 1 || f[0].dataset.id !== ST.like.focus) bad.push('第' + i + '步焦点卡不唯一');
      }
      // 走到最后一个，再连按两次 J（应停在末条），然后 K 回退一格
      ST.like.focus = list[list.length - 1].aweme_id;
      move(1); const atEnd = ST.like.focus === list[list.length - 1].aweme_id;
      const wantPrev = list[list.length - 2].aweme_id;
      move(-1); const backOk = ST.like.focus === wantPrev;
      // 头部：倒着走到第一个，再按 K 应停住
      ST.like.focus = list[0].aweme_id;
      move(-1); const atHead = ST.like.focus === list[0].aweme_id;
      // 速度
      focusFirst();
      const t1 = performance.now();
      for (let i = 0; i < 20; i++) move(1);
      const ms = performance.now() - t1;
      return {nCards: nCards, nCardsAfter: document.querySelectorAll('#grid .card').length,
              sameFirstCard: card0 === document.querySelector('#grid .card'),
              bad: bad.slice(0, 4), nBad: bad.length, atEnd: atEnd, backOk: backOk, atHead: atHead,
              ms: Math.round(ms)};
    }""")
    ck("20 步落点与原实现逐格一致", r["nBad"] == 0, r["bad"])
    ck("任何时刻都只有一张卡带焦点（且就是 ST.focus 那张）", r["nBad"] == 0, r["nBad"])
    ck("库末按 J 停住 / 按 K 正常回退 / 库首按 K 停住",
       r["atEnd"] and r["backOk"] and r["atHead"], r)
    ck("移动焦点不再重建网格（DOM 节点是同一个对象）", r["sameFirstCard"] and r["nCards"] == r["nCardsAfter"],
       {"same": r["sameFirstCard"], "n": r["nCards"]})
    ck("20 连按 < 120ms（优化前基线 404ms）", r["ms"] < 120, "%d ms（优化前 404ms）" % r["ms"])
    print("  ... 684 张那批：20 连按 %d ms（优化前 404 ms，约 %.0f 倍）" % (r["ms"], 404 / max(r["ms"], 1)))

    print("\n== A2. 卡片信息 / 标题 / 焦点描边 ==")
    r2 = pg.evaluate("""() => {
      setBatch(1);                                   // 收藏第 1 批（有视频也有图文）
      const cards = [...document.querySelectorAll('#grid .card')];
      const fmt = s => Math.floor(s / 60) + ':' + String(Math.round(s) % 60).padStart(2, '0');
      let bad = 0, vids = 0, imgs = 0, sample = [];
      for (const c of cards) {
        const d = IDX[tab][c.dataset.id];
        const txt = (c.querySelector('.dur') || {}).textContent;
        const want = (d.dur > 0) ? fmt(d.dur) : '图文';
        if (txt !== want) bad++;
        if (d.dur > 0) vids++; else imgs++;
        if (sample.length < 3) sample.push([txt, d.dur, (d.desc || '').slice(0, 12)]);
      }
      const desc = document.querySelector('#grid .card .desc');
      const cs = getComputedStyle(desc);
      // 有效描边：卡片自己画了就用它，否则看封面层（当前实现在 .shot 上）
      const ringOf = el => {
        if (!el) return {w: 0, style: 'none', color: '', where: 'none'};
        let node = el, where = 'card';
        let s = getComputedStyle(node);
        let w = parseFloat(s.outlineWidth) || 0;
        if (s.outlineStyle === 'none' || w === 0) {
          const shot = el.querySelector('.shot');
          if (shot) { node = shot; where = 'shot'; s = getComputedStyle(shot);
                      w = parseFloat(s.outlineWidth) || 0; }
        }
        return {w: w, style: s.outlineStyle, color: s.outlineColor, where: where,
                offset: s.outlineOffset};
      };
      const ring = ringOf(document.querySelector('#grid .card.focus'));
      return {n: cards.length, bad: bad, vids: vids, imgs: imgs, sample: sample,
              clamp: cs.webkitLineClamp || cs.getPropertyValue('-webkit-line-clamp'),
              ring: ring,
              overflow: cs.overflow};
    }""")
    ck("每张卡的角标 = 时长（m:ss）/ 图文，和数据类型对得上",
       r2["bad"] == 0 and r2["n"] > 0, r2)
    print("  ... %d 张：视频 %d / 图文 %d，样例 %s" % (r2["n"], r2["vids"], r2["imgs"], r2["sample"]))
    ck("标题两行截断（line-clamp=2，带省略号）", str(r2["clamp"]) == "2", r2["clamp"])
    ck("当前焦点卡有一圈强调色实线描边（卡片或封面层）",
       r2["ring"]["w"] >= 1 and r2["ring"]["style"] == "solid"
       and r2["ring"]["color"] == "rgb(201, 187, 152)", r2["ring"])

    print("\n== A3. 滚到哪 / 搜索词 / 批导航 / 清空 ==")
    scroll = pg.evaluate("""() => {
      document.querySelector("#tabs .tab[data-tab='like']").click();
      setBatch(48);
      window.scrollTo({top: 3000});
      const likeY = window.scrollY;
      document.querySelector("#tabs .tab[data-tab='fav']").click();
      const favY = window.scrollY;                       // 收藏页之前没滚过 → 回顶
      window.scrollTo({top: 600});
      const favY2 = window.scrollY;
      document.querySelector("#tabs .tab[data-tab='like']").click();
      const backY = window.scrollY;                      // 切回喜欢：应回到 3000
      document.querySelector("#tabs .tab[data-tab='fav']").click();
      const backFavY = window.scrollY;                   // 切回收藏：应回到 600
      return {likeY: likeY, favY: favY, favY2: favY2, backY: backY, backFavY: backFavY};
    }""")
    ck("切标签记住滚动位置（喜欢 3000 / 收藏 600 各自回来）",
       scroll["backY"] == scroll["likeY"] and scroll["backFavY"] == scroll["favY2"], scroll)

    qmem = pg.evaluate("""() => {
      document.querySelector("#tabs .tab[data-tab='like']").click();
      const box = document.getElementById('search');
      box.value = '#steam游戏'; box.dispatchEvent(new Event('input'));
      flushSearchRender();     // 输入是 100ms 合并渲染：这里同步收尾，否则读到的是上一帧的批导航状态
      const inLike = {q: ST.like.q, val: box.value, sclrHidden: document.getElementById('sclr').hidden,
                      nb: document.getElementById('newer').disabled, ob: document.getElementById('older').disabled,
                      nbTitle: document.getElementById('newer').title,
                      where: document.getElementById('where').textContent.slice(0, 24)};
      const beforeBatch = ST.like.batch;
      document.dispatchEvent(new KeyboardEvent('keydown', {key: ']'}));   // 搜索态 ] 应无反应
      const afterKey = {batch: ST.like.batch, q: ST.like.q};
      document.querySelector("#tabs .tab[data-tab='fav']").click();
      const inFav = {q: ST.fav.q, val: box.value};
      document.querySelector("#tabs .tab[data-tab='like']").click();
      const backLike = {q: ST.like.q, val: box.value,
                        rows: document.querySelectorAll('#grid .card').length};
      // 清空 ✕
      document.getElementById('sclr').click();
      const clr = {q: ST.like.q, val: box.value, hidden: document.getElementById('sclr').hidden,
                   nb: document.getElementById('newer').disabled,
                   rows: document.querySelectorAll('#grid .card').length};
      return {inLike: inLike, afterKey: afterKey, beforeBatch: beforeBatch,
              inFav: inFav, backLike: backLike, clr: clr};
    }""")
    ck("搜索态：批导航被禁用并写明原因",
       qmem["inLike"]["nb"] and qmem["inLike"]["ob"] and "Esc" in qmem["inLike"]["nbTitle"],
       qmem["inLike"])
    ck("搜索态：按 ] 不动批次、也不清搜索",
       qmem["afterKey"]["batch"] == qmem["beforeBatch"] and qmem["afterKey"]["q"] == "#steam游戏",
       qmem["afterKey"])
    ck("每标签搜索词切回来还在（喜欢 -> 收藏 清空 -> 喜欢 又出现）",
       qmem["inFav"]["q"] == "" and qmem["inFav"]["val"] == "" and
       qmem["backLike"]["q"] == "#steam游戏" and qmem["backLike"]["val"] == "#steam游戏",
       {"inFav": qmem["inFav"], "backLike": qmem["backLike"]})
    ck("清空 ✕：清掉搜索、回到批次列表、按钮自己藏起来",
       qmem["clr"]["q"] == "" and qmem["clr"]["val"] == "" and qmem["clr"]["hidden"]
       and not qmem["clr"]["nb"] and qmem["clr"]["rows"] > 300, qmem["clr"])

    none = pg.evaluate("""() => {
      const box = document.getElementById('search');
      box.value = 'zzz-一定搜不到-zzz'; box.dispatchEvent(new Event('input'));
      flushSearchRender();     // 同上：合并渲染，同步跑完再读空状态
      const em = document.querySelector('#grid .empty');
      const txt = em ? em.textContent : '';
      const hasBtn = !!document.getElementById('eclr');
      const width = em ? Math.round(em.getBoundingClientRect().width) : 0;
      const gridW = Math.round(document.getElementById('grid').getBoundingClientRect().width);
      const btn = document.getElementById('eclr'); if (btn) btn.click();
      return {txt: txt, hasBtn: hasBtn, q: ST[tab].q, width: width, gridW: gridW,
              rows: document.querySelectorAll('#grid .card').length};
    }""")
    ck("搜空态：写明搜的是什么 + 给「清空搜索」按钮（点了能回来）",
       "没搜到「zzz-一定搜不到-zzz」" in none["txt"] and none["hasBtn"] and none["q"] == ""
       and none["rows"] > 0, none)
    ck("空状态横跨整个网格（不是只占第一列）", none["width"] > none["gridW"] * 0.6,
       {"empty": none["width"], "grid": none["gridW"]})

    print("\n== A4. 吸顶瘦身 / 无障碍 ==")
    head = pg.evaluate("""() => {
      const hdr = document.getElementById('bar');
      const sub = document.querySelector('nav.sub');
      const box = el => { const b = el.getBoundingClientRect();
        return {top: Math.round(b.top), h: Math.round(b.height)}; };
      const top = {bar: box(hdr), sub: box(sub)};
      window.scrollTo({top: 1200});
      const after = {bar: box(hdr), sub: box(sub), y: Math.round(window.scrollY)};
      window.scrollTo({top: 0});
      return {top: top, after: after,
              barPos: getComputedStyle(hdr).position,
              subPos: getComputedStyle(sub).position,
              subTopCss: getComputedStyle(sub).top,
              brandInBar: !!document.querySelector('#bar .brand'),
              gridRole: document.querySelector('#grid').getAttribute('role'),
              gridLabel: document.querySelector('#grid').getAttribute('aria-label'),
              grain: document.querySelector('.grain').getAttribute('aria-hidden'),
              plbig: document.getElementById('plbig').getAttribute('aria-label'),
              focusOutline: getComputedStyle(document.getElementById('upd')).outlineWidth};
    }""")
    ck("顶栏和导航都吸顶：滚下去贴到 0 / 顶栏高度",
       head["barPos"] == "sticky" and head["subPos"] == "sticky"
       and head["after"]["bar"]["top"] == 0
       and head["after"]["sub"]["top"] == head["top"]["bar"]["h"], head["after"])
    ck("吸顶带 <= 110px（顶栏 + 导航合计）",
       head["top"]["bar"]["h"] + head["top"]["sub"]["h"] <= 110, head["top"])
    ck("品牌行在顶栏里（不额外占一条吸顶带）", head["brandInBar"])
    ck("网格有 role=region + aria-label", head["gridRole"] == "region" and "条" in (head["gridLabel"] or ""),
       (head["gridRole"], head["gridLabel"]))
    ck("装饰层 aria-hidden、图标按钮有 aria-label",
       head["grain"] == "true" and head["plbig"] == "全屏", head)

    print("\n== A6. 播放层：画面那一格不放控件 / 右栏不常驻按键说明 ==")
    lay = pg.evaluate("""() => {
      document.getElementById('play').classList.add('on');   // 只为量尺寸：不播任何东西
      const scr = document.querySelector('#play .screen');
      const extra = Array.from(scr.children)
        .filter(e => e.id !== 'ph' && !e.classList.contains('vp'))
        .map(e => e.tagName + '.' + (e.className || ''));
      const side = document.querySelector('#play .side');
      const out = {extra: extra,
                   kbd: !!document.getElementById('plkbd'),
                   over: side.scrollWidth - side.clientWidth,
                   aside: Math.round(side.getBoundingClientRect().width)};
      document.getElementById('play').classList.remove('on');
      return out;
    }""")
    ck("画面那一格只有画面，没有控件", not lay["extra"], lay["extra"])
    ck("右栏没有常驻的按键说明（#plkbd 已撤）", not lay["kbd"], lay)
    ck("右栏没有横向溢出", lay["over"] <= 0, lay)

    pg.screenshot(path=str(SHOT / "grid_top.png"))
    pg.evaluate("() => window.scrollTo({top: 1500})")
    time.sleep(0.4)
    pg.screenshot(path=str(SHOT / "grid_scrolled.png"))
    pg.evaluate("() => window.scrollTo({top: 0})")
    time.sleep(0.3)
    print("  ... 截图 -> %s" % SHOT)

    print("\n== A5. 设置入口（, 和 ?）==")
    st = pg.evaluate("""() => {
      const s = () => document.getElementById('set').classList.contains('on');
      document.dispatchEvent(new KeyboardEvent('keydown', {key: '?'}));
      const q = s();
      document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
      const closed = !s();
      document.dispatchEvent(new KeyboardEvent('keydown', {key: ','}));
      const comma = s();
      document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
      return {q: q, closed: closed, comma: comma};
    }""")
    ck("? 也能开设置，Esc 关；, 照旧", st["q"] and st["closed"] and st["comma"], st)

    ck("A 段没有 JS 报错", not errs, errs[:2])

    print("\n== B. 播放层（解析服务 %s）==" % ("在" if resolver_up() else "不在"))
    if resolver_up():
        pg2 = b.new_page(viewport={"width": 1536, "height": 864})
        errs2 = []
        pg2.on("pageerror", lambda e: errs2.append(str(e)))
        pg2.goto(PAGE.as_uri())
        pg2.wait_for_load_state("load")
        time.sleep(0.8)

        # 找一条真视频（用解析服务确认 kind）
        vid = None
        for aid in pg2.evaluate("() => DATA.fav.slice(0, 20).map(d => d.aweme_id)"):
            try:
                from bridge_test_util import resolve
                j = resolve(aid, timeout=25)
                if j.get("kind") == "video" and j.get("ok"):
                    vid = aid
                    break
            except Exception:
                pass
        ck("收藏里能找到一条真视频", bool(vid), vid)
        if vid:
            pg2.evaluate("(id) => openPlay(id)", vid)
            t0 = time.time()
            ok = False
            while time.time() - t0 < 30:
                if pg2.evaluate("() => { const v = document.querySelector('#play video'); return !!v && v.readyState >= 2; }"):
                    ok = True
                    break
                time.sleep(0.3)
            ck("直链视频出画面", ok)
            # 点画面 = 暂停 / 继续（真鼠标点在画面中心）
            box = pg2.evaluate("""() => {
              const v = document.querySelector('#play video');
              const r = v.getBoundingClientRect();
              return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
                      paused: v.paused};
            }""")
            pg2.mouse.click(box["x"], box["y"])
            time.sleep(0.5)
            paused = pg2.evaluate("() => document.querySelector('#play video').paused")
            pg2.mouse.click(box["x"], box["y"])
            time.sleep(0.6)
            playing = pg2.evaluate("() => { const v = document.querySelector('#play video'); return !v.paused; }")
            ck("点画面 = 暂停，再点 = 继续", box["paused"] is False and paused and playing,
               {"before": box["paused"], "afterClick": paused, "after2": playing})

            # 复制链接
            link = pg2.evaluate("""() => {
              const b = document.getElementById('pllink');
              const t0 = b.textContent; b.click();
              return new Promise(res => setTimeout(() => res({before: t0, after: b.textContent}), 400));
            }""")
            ck("右栏「复制链接」在，点了有反馈",
               link["before"] == "复制链接" and link["after"] in ("✓ 已复制", "复制失败"), link)

            # Shift+O 去抖音原页（新开一个标签页）
            try:
                with pg2.context.expect_page(timeout=6000) as pinfo:
                    pg2.keyboard.press("Shift+O")
                pop = pinfo.value
                url = pop.url
                pop.close()
                ck("播放层里 Shift+O 打开抖音原页", "douyin.com/video/" in url, url)
            except Exception as e:
                ck("播放层里 Shift+O 打开抖音原页", False, repr(e)[:80])

            pg2.screenshot(path=str(SHOT / "play_layer.png"))
        ck("B 段没有 JS 报错", not errs2, errs2[:2])
    else:
        print("  ... 解析服务没在跑，跳过 B 段")

    b.close()

print()
print("FAILED: %s" % (fails or "无，全部通过"))
sys.exit(1 if fails else 0)
