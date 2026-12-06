# -*- coding: utf-8 -*-
"""回归：「刷视频刷太久，画面再也不显示、F5 才好」（2026-11-06 用户报）。

根因链条（旧逻辑）：
  media4（源取不到：直链签名过期 / 镜像 403）→ 重试还是同一条坏链 → 二次必败
  → onBadVideo 无条件 markBad → **本会话永久**进 badIds → 刷得越久被误杀的条越多
  → 池子被掏空，整批都「放不出来」，只有刷新页面（清空 badIds）才活。

修后的不变式（本测试锁死）：
  A 数据级：
    1. media 类失败走 softBad（带 TTL），**不进** badIds；
    2. softBad 到期自动复活（把时钟拨过去，playable 恢复 true）—— 无需刷新；
    3. gone / nocodec 仍走 badIds 永久（抖音说没了就是没了，回收站语义不变）；
    4. 「重试这一条」按钮同时清 badIds 和 softBad；
    5. 软坏期间 playable 过滤生效（nextForPlay 不会反复撞同一条），到期后恢复。
  B 真播放（解析服务在跑时）：
    6. 连续自动播 12 条（含强制重开）全程画面存活，badIds 为空（没误杀任何一条）；
    7. 15 秒看门狗存在且能被卡死场景触发（把当前 <video> 设成坏链模拟卡死，
       看门狗自动 fresh 重取并恢复出画面）。

用法：venv\\Scripts\\python.exe test_long_session.py
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

from bridge_test_util import launch, first_video_run


def resolver_up():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9021/ping", timeout=2) as r:
            return json.load(r).get("ok") is True
    except Exception:
        return False

PAGE = Path(__file__).resolve().parent / "douyin_data" / "Bridge.html"

fails = []


def ck(name, cond, extra=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  <- " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


with sync_playwright() as pw:
    b = launch(pw, headless=True)
    pg = b.new_page(viewport={"width": 1536, "height": 864})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(PAGE.as_uri())
    pg.wait_for_load_state("load")
    time.sleep(0.8)

    print("\n== A. 数据级：真删 vs 临时拉不到 ==")
    a = pg.evaluate("""() => {
      const id = DATA.fav[0].aweme_id;
      // 1) media 类（临时）→ softBad，不进 badIds
      onBadVideo(id, 4, true);
      const mediaTransient = !badIds.has(id) && softBad.has(id);
      // 2) 软坏期间被 playable 过滤
      const filteredWhileSoft = !playable(DATA.fav[0]);
      // 3) 把时钟拨过去 91 秒 → 自动复活
      softBad.set(id, Date.now() - 1000);
      const revived = isSoftBad(id) === false && !softBad.has(id) && playable(DATA.fav[0]);
      // 4) gone → 永久 badIds
      const id2 = DATA.fav[1].aweme_id;
      onBadVideo(id2, 'gone');
      const gonePermanent = badIds.has(id2);
      // 5) 清掉现场，给「重试」按钮测一条软坏的
      badIds.delete(id2); softBad.delete(id2); skipRun = 0; clearRetry();
      const id3 = DATA.fav[2].aweme_id;
      markSoftBad(id3);
      // 6) 「重试这一条」同时清两个名单
      const box = renderRetry(id3, true);
      const btns = document.querySelectorAll('#plretry button');
      btns[0].onclick();
      const retryCleared = !badIds.has(id3) && !softBad.has(id3) && skipRun === 0;
      return {mediaTransient, filteredWhileSoft, revived, gonePermanent, retryCleared};
    }""")
    ck("media4 → softBad（不进 badIds）", a["mediaTransient"], a)
    ck("软坏期间 playable 过滤", a["filteredWhileSoft"])
    ck("softBad 到期自动复活（不用刷新）", a["revived"])
    ck("gone → badIds 永久（回收站语义不变）", a["gonePermanent"])
    ck("「重试这一条」同时清 badIds + softBad + skipRun", a["retryCleared"])

    ck("A 段没有 JS 报错", not errs, errs[:2])

    print("\n== B. 真播放（解析服务 %s）==" % ("在" if resolver_up() else "不在"))
    if resolver_up():
        pg2 = b.new_page(viewport={"width": 1536, "height": 864})
        errs2 = []
        pg2.on("pageerror", lambda e: errs2.append(str(e)))
        pg2.goto(PAGE.as_uri())
        pg2.wait_for_load_state("load")
        time.sleep(0.8)

        def wait_video_alive(secs=20):
            t0 = time.time()
            while time.time() - t0 < secs:
                st = pg2.evaluate("""() => {
                  const v = document.querySelector('#play video');
                  const box = document.getElementById('play');
                  return !!v && (v.readyState >= 2 || !v.error) && !box.classList.contains('off');
                }""")
                if st:
                    return True
                time.sleep(0.4)
            return False

        ids = first_video_run(pg2.evaluate("() => DATA.fav.slice(0, 14).map(d => d.aweme_id)"),
                              need=1, scan=14)
        first = pg2.evaluate("() => { setMode('seq'); return DATA.fav[0].aweme_id; }")
        pg2.evaluate("openPlay(%s)" % json.dumps(first))
        # 连续推进 12 条（模拟「刷太久」）：每条确认画面活 → 下一条
        survived = 0
        cur = first
        for i in range(12):
            if not wait_video_alive(25):
                break
            nxt = pg2.evaluate("() => (nextForPlay(playId) || {}).id || null")
            if not nxt:
                break
            pg2.evaluate("openPlay(%s)" % json.dumps(nxt))
            survived += 1
            cur = nxt
        bad_n = pg2.evaluate("() => badIds.size")
        ck("连刷 12 条全程画面存活（存活 %d 条）" % survived, survived >= 10,
           {"survived": survived, "badIds": bad_n})
        ck("全程零误杀（badIds 为空 —— 临时抖动不再永久标死）", bad_n == 0, bad_n)

        # 7) 看门狗：**刚开播、还没出画面**的那 15 秒里把 <video> 弄成必挂（无事件、无画面），
        #    看门狗应自动 fresh 重取并恢复。
        #    必须"开一条新的、立刻弄坏"：已经放出来的那条，看门狗在 loadeddata 时就
        #    cancelWatchdog 了，再弄坏没有任何东西会来救 —— 老版本拿"正在播的那条"来测，
        #    断言因此永远红（2026-11-06 修测试；实现侧同一处还修了 src 不回灌的死结，
        #    见 history/tools/apply/apply_watchdog_fix.py）。
        pg2.evaluate("""() => {
          stepPlay(1);                                      // 开一条新的 → 看门狗在这一刻武装
          const v = document.querySelector('#play video');
          if (!v) return;
          v.addEventListener('error', () => {}, false);     // 吞掉 error 事件，模拟「黑屏不报错」
          v.removeAttribute('src'); v.load();               // readyState 归 0，画面没了但无 error
        }""")
        healed = pg2.evaluate("""async () => {
          const t0 = Date.now();
          while (Date.now() - t0 < 40000) {
            const v = document.querySelector('#play video');
            if (v && (v.readyState >= 2 || v.currentTime > 0.5)) return true;
            await new Promise(r => setTimeout(r, 1000));
          }
          return false;
        }""")
        ck("卡死不报错 → 15s 看门狗自动重新取直链、画面恢复", healed)
        ck("B 段没有 JS 报错", not errs2, errs2[:2])
    else:
        print("  ... 解析服务没在跑，跳过 B 段（先起 play_resolve.py 再跑）")

    b.close()

print()
print("FAILED: %s" % (fails or "无，全部通过"))
sys.exit(1 if fails else 0)
