# 第六轮：合成大库 DOM 渲染性能反馈回路

本子任务仅新增 `diagnostics_render_performance.py` 与本报告，未改生产、runner、既有测试。父代理同期只处理预载模式路径；下方 source hash 变化来自该并行工作。最终三组对照完整 source hash 相同，渲染片段 hash 也相同。结论：保留现有渲染，不引入导航缓存；当前没有已证实且足够有价值的局部生产优化。

## 已执行命令与结果

```powershell
.\venv\Scripts\python.exe diagnostics_render_performance.py --report docs/2026-11-12-quality-round-6-render.md
.\venv\Scripts\python.exe diagnostics_render_performance.py --probe-nav-cache --cold-runs 1 --cycles 10 --report docs/2026-11-12-quality-round-6-render.md
.\venv\Scripts\python.exe diagnostics_render_performance.py --batch-size 1 --cold-runs 1 --cycles 5 --report docs/2026-11-12-quality-round-6-render.md
# 最终同源三组：依次基线、只缓存buildNav、只减少可见卡数（保持45批）
.\venv\Scripts\python.exe diagnostics_render_performance.py --cold-runs 1 --cycles 5 --report docs/2026-11-12-quality-round-6-render.md
.\venv\Scripts\python.exe diagnostics_render_performance.py --cold-runs 1 --cycles 5 --probe-nav-cache --report docs/2026-11-12-quality-round-6-render.md
.\venv\Scripts\python.exe diagnostics_render_performance.py --cold-runs 1 --cycles 5 --visible-limit 1 --report docs/2026-11-12-quality-round-6-render.md
```

全部退出 0，均 `RESULT 4/4 structural checks passed`；真实 Edge 157.0.4341.46，1536×864，无运行时异常。默认命令无需报告参数，可直接 stdout 输出全部样本。报告参数只允许 docs/*round-6-render*.md 并追加证据。没有注册 runner。

## 回路与计时口径

- 读技能 catalog，加载 diagnosing-bugs，读取 GLOSSARY 与第五轮总报告后执行。仅读 douyin_lib.py 文本，以 AST.literal_eval 提取当前 HTML；不 import 生产模块，不读账户/实际数据/profile。临时 Playwright Edge 非持久上下文；全部请求先拦截，fixture HTML 与本地合成 SVG 封面内存 fulfill，其余 abort。未访问外网。封面成功返回的合成条件与实际缺失封面不同，结论限于这套受控回路。
- fixture 为 27,000 条喜欢，600/批共45批，其余4个合成视图各600条；两个分类使 paintCatTabs 路径真实执行。首屏直接设置喜欢作为合成启动条件。往返顺序 fav→like→hot→like，5轮共20次；同标签、原状态直接 render 各5次。同步调用真实函数，不声称 CDP eval 是用户点击事件派发总耗时。
- `sync_js_ms` 是 setTab/render 同步边界，包含其中同步DOM操作和可能强制布局；嵌套函数时间不相加。CDP LayoutDuration/RecalcStyleDuration 单独报告引擎计数。CDP ScriptDuration 在 Runtime.evaluate 热调用中没有覆盖同步JS（可见约0.03ms），所以热路径以 performance.now 为准。
- `to_two_raf_ms` 是调用至两次 rAF 回调的页面时间，包括帧调度/布局等；它不是 compositor 已呈现的证明。Python `python_total_ms` 额外含协议与调度。首屏 `python_navigation_to_two_raf_ms` 从 goto 到 load 后两帧，浏览器启动另记；不能把其2秒级时间归于单次 render。CDP各Duration有嵌套，不求和。
- 全部延迟数据是描述性基线，没有编造50/100ms门槛。红灯只绑定真实结构合同：首屏一次 render、一批卡、正确焦点、同标签零render且节点保留、无异常。无已知延迟预算就不制造性能红灯。相同命令可再次测分布并检查合同。

## 基线与最小化

第一次有效3文档首屏：render 20.1/15.8/16.6ms；导航至load+两帧 2534.9/2403.0/2417.5ms；CDP脚本811.4–828.6ms、布局112.8–125.3ms、样式11.9–13.4ms；首个内容绘制732/520/516ms。新文档不等于冷OS缓存，3次仍共用同一临时context。浏览器启动另计。

最终同源对照（ms，中位；往返n=20，直接render n=5）：

| 场景 | 同步JS | 到两rAF | Python总时间 | CDP布局 | CDP样式 |
|---|---:|---:|---:|---:|---:|
| 600卡往返基线 |29.30|67.00|76.66|7.254|5.521|
| 仅buildNav节点缓存往返 |28.20|55.45|58.98|6.631|4.894|
| 保持45批，仅可见1卡往返 |0.60|10.00|13.17|0.733|1.089|
| 600卡原状态喜欢render |27.00|47.60|50.36|5.498|3.483|
| 600卡原状态分类render |41.00|164.20|170.02|70.025|23.049|
| 1卡原状态喜欢render |0.70|10.80|13.63|0.537|0.291|
| 1卡原状态分类render |0.40|10.20|13.17|0.536|0.886|

最小重复工作：相同状态直接一次render，grid/年导航/分类标签节点身份均更换，相关innerHTML各写一次（通过写次数和节点身份判定，不序列化整棵树）。单卡仍重建导航，但成本小。setTab同标签5次均零render、零innerHTML写入、保留原card；已有早退工作正常。原状态render是诊断最小复现，不声称产品交互一定多余调用它。

先前探索 `--batch-size 1` 误将批次数也变为27,000，喜欢render反到92.2ms且buildStrip主导；此数据保留作为失败实验，明确不用于卡数归因。随后新增 `--visible-limit 1` 仅替换临时页visible返回值，保持27k DATA与45批，才得到上述可归因对照。

## 排名假设、探针和结论

1. 导航重复节点创建占主导 → 仅缓存buildNav应显著、稳定降低同步时间。临时节点缓存18/20命中，buildNav由20次降2次；但最终往返JS仅29.3→28.2ms，前一组26.35→25.8ms，P95没有稳定改善。600卡基线buildNav+buildStrip+paintCatTabs累计约4.0ms/render累计612.8ms（0.65%；navIndex为buildNav内部，避免重复加）。假设不支持，缓存还新增元数据签名/节点生命周期复杂度，未应用。
2. 网格DOM规模主导 → 保持元数据只把可见600卡降1卡，应减少同步与布局。29.3→0.6ms，布局7.254→0.733ms；支持。但减少实际可见卡会改变体验，需要独立产品设计，非本轮局部补丁。
3. 分类额外DOM/样式主导分类成本 → 相同卡数分类布局应持续较高、降1卡后差异收缩。600卡分类70.025ms vs喜欢5.498ms；1卡0.536ms vs0.537ms；支持规模相关，尚未单独隔离具体CSS选择器/事件绑定，不声称唯一根因。
4. 首屏非render工作主导 → 首屏同步render远小于总时间。15.8–20.1ms vs2403–2535ms；支持。具体全库初始化、脚本解析、Playwright逐图拦截与加载各占比尚未CPU profile拆分，暂不归为纯生产初始化缺陷。

## 局部建议

- 保留现有同标签早退、第五轮query cache。buildNav/paintCatTabs无需为本次样本新增缓存。
- 将本脚本作为手工前后测量回路：同机同Edge、同源hash、同fixture参数采样，先看结构合同与工作量，再看JS/布局/总时间分布。以当前报告为基线，不强求造红。
- 若后续用户实际报告分类切换顿挫，优先单独测600卡网格生成/分类CSS与布局；先保持可见条数、导航行为和键盘焦点语义，再设计增量DOM方案。当前证据不支持贸然加全标签DOM缓存（内存/失效语义尚未测）。

下方保存每次脚本原始结构化证据及代表样本。


## Raw evidence: baseline / batch 600

```json
{
  "browser": "157.0.4341.46",
  "source_sha256": "cfc3106e1c465bff097c4098b480483baeb57ba68557ec54d354cfa9b3c3f5f7",
  "synthetic_like_rows": 27000,
  "visible_batch_rows": 600,
  "mode": "baseline",
  "isolation": "AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted",
  "browser_launch_ms": 332.232,
  "cold": [
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "buildNav": {
          "count": 1,
          "ms": 0.30000000074505806
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.2999999988824129
        },
        "render": {
          "count": 1,
          "ms": 20.09999999962747
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2328.7000000011176,
        "navigationId": 6845,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 6.200000001117587,
        "domainLookupStart": 6.200000001117587,
        "domainLookupEnd": 6.200000001117587,
        "connectStart": 6.200000001117587,
        "secureConnectionStart": 0,
        "connectEnd": 6.200000001117587,
        "requestStart": 6.200000001117587,
        "responseStart": 482.90000000037253,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 483,
        "transferSize": 9049079,
        "encodedBodySize": 9048779,
        "decodedBodySize": 9048779,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2325.2000000011176,
        "domContentLoadedEventStart": 2325.300000000745,
        "domContentLoadedEventEnd": 2325.300000000745,
        "domComplete": 2326.5,
        "loadEventStart": 2328.7000000011176,
        "loadEventEnd": 2328.7000000011176,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 732
        },
        {
          "name": "first-contentful-paint",
          "startTime": 732
        }
      ],
      "python_navigation_to_two_raf_ms": 2534.871,
      "cdp": {
        "LayoutDuration": 125.257,
        "RecalcStyleDuration": 13.435,
        "ScriptDuration": 828.599,
        "TaskDuration": 2016.845,
        "LayoutCount": 79,
        "RecalcStyleCount": 82
      }
    },
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "buildNav": {
          "count": 1,
          "ms": 0.5
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.40000000037252903
        },
        "render": {
          "count": 1,
          "ms": 15.799999998882413
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2277.89999999851,
        "navigationId": 2894,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 1.3999999985098839,
        "domainLookupStart": 1.3999999985098839,
        "domainLookupEnd": 1.3999999985098839,
        "connectStart": 1.3999999985098839,
        "secureConnectionStart": 0,
        "connectEnd": 1.3999999985098839,
        "requestStart": 1.3999999985098839,
        "responseStart": 413.09999999962747,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 413.09999999962747,
        "transferSize": 9049079,
        "encodedBodySize": 9048779,
        "decodedBodySize": 9048779,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2217.39999999851,
        "domContentLoadedEventStart": 2217.5,
        "domContentLoadedEventEnd": 2217.5,
        "domComplete": 2276.199999999255,
        "loadEventStart": 2277.89999999851,
        "loadEventEnd": 2277.89999999851,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 520
        },
        {
          "name": "first-contentful-paint",
          "startTime": 520
        }
      ],
      "python_navigation_to_two_raf_ms": 2403.003,
      "cdp": {
        "LayoutDuration": 113.61,
        "RecalcStyleDuration": 11.872,
        "ScriptDuration": 811.444,
        "TaskDuration": 1959.983,
        "LayoutCount": 79,
        "RecalcStyleCount": 84
      }
    },
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "buildNav": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.2999999988824129
        },
        "render": {
          "count": 1,
          "ms": 16.59999999962747
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2290,
        "navigationId": 6438,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 1.199999999254942,
        "domainLookupStart": 1.199999999254942,
        "domainLookupEnd": 1.199999999254942,
        "connectStart": 1.199999999254942,
        "secureConnectionStart": 0,
        "connectEnd": 1.199999999254942,
        "requestStart": 1.199999999254942,
        "responseStart": 391.69999999925494,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 391.69999999925494,
        "transferSize": 9049079,
        "encodedBodySize": 9048779,
        "decodedBodySize": 9048779,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2216.7999999988824,
        "domContentLoadedEventStart": 2216.89999999851,
        "domContentLoadedEventEnd": 2217,
        "domComplete": 2287.5999999996275,
        "loadEventStart": 2290,
        "loadEventEnd": 2290,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 516
        },
        {
          "name": "first-contentful-paint",
          "startTime": 516
        }
      ],
      "python_navigation_to_two_raf_ms": 2417.486,
      "cdp": {
        "LayoutDuration": 112.81,
        "RecalcStyleDuration": 13.227,
        "ScriptDuration": 823.914,
        "TaskDuration": 1993.763,
        "LayoutCount": 79,
        "RecalcStyleCount": 84
      }
    }
  ],
  "groups": {
    "roundtrip": {
      "sync_js_ms": {
        "median": 26.35,
        "p95": 32.4,
        "min": 15.3,
        "max": 40.3
      },
      "to_two_raf_ms": {
        "median": 56.3,
        "p95": 167.6,
        "min": 41.8,
        "max": 197.2
      },
      "post_sync_to_two_raf_ms": {
        "median": 28.55,
        "p95": 143.4,
        "min": 19.2,
        "max": 176
      },
      "python_total_ms": {
        "median": 62.977,
        "p95": 177.42,
        "min": 44.515,
        "max": 200.514
      },
      "n": 20,
      "render": {
        "calls": 20,
        "total_ms": 509.3,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 20,
        "total_ms": 1.3,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 20,
        "total_ms": 2.0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.6,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 20,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 5.936,
      "cdp_RecalcStyleDuration_median": 4.535,
      "cdp_ScriptDuration_median": 0.028,
      "cdp_TaskDuration_median": 62.842,
      "cdp_LayoutCount_median": 3.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "same-tab": {
      "sync_js_ms": {
        "median": 0,
        "p95": 0,
        "min": 0,
        "max": 0
      },
      "to_two_raf_ms": {
        "median": 10.8,
        "p95": 11.8,
        "min": 8.3,
        "max": 11.8
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.8,
        "p95": 11.8,
        "min": 8.3,
        "max": 11.8
      },
      "python_total_ms": {
        "median": 13.528,
        "p95": 15.706,
        "min": 12.342,
        "max": 15.706
      },
      "n": 5,
      "render": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.0,
      "cdp_RecalcStyleDuration_median": 0.663,
      "cdp_ScriptDuration_median": 0.023,
      "cdp_TaskDuration_median": 4.679,
      "cdp_LayoutCount_median": 0,
      "cdp_RecalcStyleCount_median": 2
    },
    "unchanged-render": {
      "sync_js_ms": {
        "median": 25,
        "p95": 27.1,
        "min": 24.8,
        "max": 27.1
      },
      "to_two_raf_ms": {
        "median": 44.8,
        "p95": 49.1,
        "min": 41.7,
        "max": 49.1
      },
      "post_sync_to_two_raf_ms": {
        "median": 19.2,
        "p95": 22,
        "min": 16.9,
        "max": 22
      },
      "python_total_ms": {
        "median": 48.294,
        "p95": 52.06,
        "min": 43.937,
        "max": 52.06
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 127.4,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0.3,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.6,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 5.192,
      "cdp_RecalcStyleDuration_median": 3.316,
      "cdp_ScriptDuration_median": 0.025,
      "cdp_TaskDuration_median": 47.1,
      "cdp_LayoutCount_median": 3,
      "cdp_RecalcStyleCount_median": 3
    },
    "unchanged-hot-render": {
      "sync_js_ms": {
        "median": 36.1,
        "p95": 41.7,
        "min": 35.3,
        "max": 41.7
      },
      "to_two_raf_ms": {
        "median": 157.4,
        "p95": 173.8,
        "min": 145.3,
        "max": 173.8
      },
      "post_sync_to_two_raf_ms": {
        "median": 122.1,
        "p95": 133.1,
        "min": 109.2,
        "max": 133.1
      },
      "python_total_ms": {
        "median": 163.538,
        "p95": 176.595,
        "min": 147.917,
        "max": 176.595
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 187.8,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.3,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 64.734,
      "cdp_RecalcStyleDuration_median": 22.03,
      "cdp_ScriptDuration_median": 0.02,
      "cdp_TaskDuration_median": 169.21,
      "cdp_LayoutCount_median": 1,
      "cdp_RecalcStyleCount_median": 1
    }
  },
  "checks": [
    {
      "name": "large-library boot has one render and one visible batch",
      "passed": true
    },
    {
      "name": "switch retains single focus and correct card count",
      "passed": true
    },
    {
      "name": "same-tab selection performs no render or grid replacement",
      "passed": true
    },
    {
      "name": "browser runtime errors absent",
      "passed": true
    }
  ],
  "blocked_request_counts": {
    "http:fetch": 6,
    "http:image": 6
  },
  "errors": [],
  "units": "All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.",
  "budgets": "No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.",
  "representative_samples": {
    "roundtrip": {
      "action": "fav",
      "sync_js_ms": 19.300000000745058,
      "to_two_raf_ms": 75.90000000037253,
      "post_sync_to_two_raf_ms": 56.59999999962747,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.10000000149011612
        },
        "render": {
          "count": 1,
          "ms": 19
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "fav",
      "python_total_ms": 78.60020000043733,
      "cdp": {
        "LayoutDuration": 7.118,
        "RecalcStyleDuration": 3.987,
        "ScriptDuration": 0.029,
        "TaskDuration": 93.079,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "roundtrip"
    },
    "same-tab": {
      "action": "like",
      "sync_js_ms": 0,
      "to_two_raf_ms": 8.300000000745058,
      "post_sync_to_two_raf_ms": 8.300000000745058,
      "calls": {},
      "html": {},
      "cards": 600,
      "focus_count": 1,
      "retained_card": true,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 15.706399999544374,
      "cdp": {
        "LayoutDuration": 0.0,
        "RecalcStyleDuration": 1.046,
        "ScriptDuration": 0.021,
        "TaskDuration": 10.681,
        "LayoutCount": 0,
        "RecalcStyleCount": 3
      },
      "group": "same-tab"
    },
    "unchanged-render": {
      "action": "same-render",
      "sync_js_ms": 24.800000000745058,
      "to_two_raf_ms": 41.70000000111759,
      "post_sync_to_two_raf_ms": 16.90000000037253,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.19999999925494194
        },
        "render": {
          "count": 1,
          "ms": 24.800000000745058
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 43.93700000036915,
      "cdp": {
        "LayoutDuration": 4.232,
        "RecalcStyleDuration": 3.056,
        "ScriptDuration": 0.02,
        "TaskDuration": 43.487,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-render"
    },
    "unchanged-hot-render": {
      "action": "same-render",
      "sync_js_ms": 36.09999999962747,
      "to_two_raf_ms": 145.30000000074506,
      "post_sync_to_two_raf_ms": 109.20000000111759,
      "calls": {
        "paintCatTabs": {
          "count": 1,
          "ms": 0
        },
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 36.09999999962747
        }
      },
      "html": {
        "catTabsInner": {
          "writes": 1
        },
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": false,
      "tab": "hot",
      "python_total_ms": 147.9174999985844,
      "cdp": {
        "LayoutDuration": 58.212,
        "RecalcStyleDuration": 20.268,
        "ScriptDuration": 0.019,
        "TaskDuration": 152.347,
        "LayoutCount": 1,
        "RecalcStyleCount": 2
      },
      "group": "unchanged-hot-render"
    }
  }
}
```


## Raw evidence: navigation-node-cache-hypothesis-probe / batch 600

```json
{
  "browser": "157.0.4341.46",
  "source_sha256": "2c99898d2815f0c6755a90e8931b2f634d5ceeb97a0001f4bc2aced4e557d54a",
  "synthetic_like_rows": 27000,
  "visible_batch_rows": 600,
  "mode": "navigation-node-cache-hypothesis-probe",
  "isolation": "AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted",
  "browser_launch_ms": 330.314,
  "cold": [
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.19999999925494194
        },
        "buildNav": {
          "count": 1,
          "ms": 0.19999999925494194
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.40000000037252903
        },
        "render": {
          "count": 1,
          "ms": 17.799999998882413
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2275,
        "navigationId": 8793,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 5.099999999627471,
        "domainLookupStart": 5.099999999627471,
        "domainLookupEnd": 5.099999999627471,
        "connectStart": 5.099999999627471,
        "secureConnectionStart": 0,
        "connectEnd": 5.099999999627471,
        "requestStart": 5.099999999627471,
        "responseStart": 437.5,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 437.59999999962747,
        "transferSize": 9050053,
        "encodedBodySize": 9049753,
        "decodedBodySize": 9049753,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2271.699999999255,
        "domContentLoadedEventStart": 2271.699999999255,
        "domContentLoadedEventEnd": 2271.699999999255,
        "domComplete": 2273.0999999996275,
        "loadEventStart": 2275,
        "loadEventEnd": 2275,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 692
        },
        {
          "name": "first-contentful-paint",
          "startTime": 692
        }
      ],
      "python_navigation_to_two_raf_ms": 2482.476,
      "cdp": {
        "LayoutDuration": 124.612,
        "RecalcStyleDuration": 13.369,
        "ScriptDuration": 824.726,
        "TaskDuration": 2011.995,
        "LayoutCount": 79,
        "RecalcStyleCount": 82
      }
    }
  ],
  "groups": {
    "roundtrip": {
      "sync_js_ms": {
        "median": 25.8,
        "p95": 35,
        "min": 15.4,
        "max": 36.8
      },
      "to_two_raf_ms": {
        "median": 53.15,
        "p95": 172.1,
        "min": 40.9,
        "max": 193.3
      },
      "post_sync_to_two_raf_ms": {
        "median": 21.5,
        "p95": 149.8,
        "min": 18.6,
        "max": 170.4
      },
      "python_total_ms": {
        "median": 58.31,
        "p95": 178.845,
        "min": 45.73,
        "max": 198.57
      },
      "n": 40,
      "render": {
        "calls": 40,
        "total_ms": 1086.9,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 2,
        "total_ms": 0.1,
        "cache_hits": 38
      },
      "buildStrip": {
        "calls": 40,
        "total_ms": 3.4,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 10,
        "total_ms": 0.8,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 2,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 5.827,
      "cdp_RecalcStyleDuration_median": 4.245,
      "cdp_ScriptDuration_median": 0.025,
      "cdp_TaskDuration_median": 59.129,
      "cdp_LayoutCount_median": 3.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "same-tab": {
      "sync_js_ms": {
        "median": 0.0,
        "p95": 0,
        "min": 0,
        "max": 0
      },
      "to_two_raf_ms": {
        "median": 10.85,
        "p95": 11.7,
        "min": 9.8,
        "max": 11.7
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.85,
        "p95": 11.7,
        "min": 9.8,
        "max": 11.7
      },
      "python_total_ms": {
        "median": 13.604,
        "p95": 15.231,
        "min": 12.967,
        "max": 15.231
      },
      "n": 10,
      "render": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.0,
      "cdp_RecalcStyleDuration_median": 0.771,
      "cdp_ScriptDuration_median": 0.026,
      "cdp_TaskDuration_median": 4.813,
      "cdp_LayoutCount_median": 0.0,
      "cdp_RecalcStyleCount_median": 2.0
    },
    "unchanged-render": {
      "sync_js_ms": {
        "median": 28.45,
        "p95": 31.7,
        "min": 24,
        "max": 31.7
      },
      "to_two_raf_ms": {
        "median": 50.95,
        "p95": 53.9,
        "min": 45.5,
        "max": 53.9
      },
      "post_sync_to_two_raf_ms": {
        "median": 22.25,
        "p95": 24.1,
        "min": 20,
        "max": 24.1
      },
      "python_total_ms": {
        "median": 53.507,
        "p95": 57.613,
        "min": 48.886,
        "max": 57.613
      },
      "n": 10,
      "render": {
        "calls": 10,
        "total_ms": 280.5,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 10
      },
      "buildStrip": {
        "calls": 10,
        "total_ms": 1.8,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 5.733,
      "cdp_RecalcStyleDuration_median": 3.531,
      "cdp_ScriptDuration_median": 0.029,
      "cdp_TaskDuration_median": 52.489,
      "cdp_LayoutCount_median": 3.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "unchanged-hot-render": {
      "sync_js_ms": {
        "median": 38.2,
        "p95": 42.5,
        "min": 35.7,
        "max": 42.5
      },
      "to_two_raf_ms": {
        "median": 159.9,
        "p95": 187,
        "min": 149.2,
        "max": 187
      },
      "post_sync_to_two_raf_ms": {
        "median": 120.65,
        "p95": 147.2,
        "min": 111,
        "max": 147.2
      },
      "python_total_ms": {
        "median": 164.403,
        "p95": 192.809,
        "min": 155.265,
        "max": 192.809
      },
      "n": 10,
      "render": {
        "calls": 10,
        "total_ms": 383.9,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 10
      },
      "buildStrip": {
        "calls": 10,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 10,
        "total_ms": 1.2,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 66.004,
      "cdp_RecalcStyleDuration_median": 21.693,
      "cdp_ScriptDuration_median": 0.025,
      "cdp_TaskDuration_median": 166.416,
      "cdp_LayoutCount_median": 1.0,
      "cdp_RecalcStyleCount_median": 1.0
    }
  },
  "checks": [
    {
      "name": "large-library boot has one render and one visible batch",
      "passed": true
    },
    {
      "name": "switch retains single focus and correct card count",
      "passed": true
    },
    {
      "name": "same-tab selection performs no render or grid replacement",
      "passed": true
    },
    {
      "name": "browser runtime errors absent",
      "passed": true
    }
  ],
  "blocked_request_counts": {
    "http:fetch": 2,
    "http:image": 3
  },
  "errors": [],
  "units": "All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.",
  "budgets": "No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.",
  "representative_samples": {
    "roundtrip": {
      "action": "fav",
      "sync_js_ms": 19.799999998882413,
      "to_two_raf_ms": 77.29999999888241,
      "post_sync_to_two_raf_ms": 57.5,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 19.699999999254942
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "fav",
      "python_total_ms": 79.99000000017986,
      "cdp": {
        "LayoutDuration": 6.416,
        "RecalcStyleDuration": 4.144,
        "ScriptDuration": 0.03,
        "TaskDuration": 95.259,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "roundtrip"
    },
    "same-tab": {
      "action": "like",
      "sync_js_ms": 0,
      "to_two_raf_ms": 11.700000001117587,
      "post_sync_to_two_raf_ms": 11.700000001117587,
      "calls": {},
      "html": {},
      "cards": 600,
      "focus_count": 1,
      "retained_card": true,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 15.230800001518219,
      "cdp": {
        "LayoutDuration": 0.0,
        "RecalcStyleDuration": 1.259,
        "ScriptDuration": 0.02,
        "TaskDuration": 6.911,
        "LayoutCount": 0,
        "RecalcStyleCount": 2
      },
      "group": "same-tab"
    },
    "unchanged-render": {
      "action": "same-render",
      "sync_js_ms": 28.100000001490116,
      "to_two_raf_ms": 51.90000000037253,
      "post_sync_to_two_raf_ms": 23.799999998882413,
      "calls": {
        "buildNav": {
          "count": 0,
          "ms": 0,
          "cache_hits": 1
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "render": {
          "count": 1,
          "ms": 28.100000001490116
        }
      },
      "html": {
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 54.954900000666385,
      "cdp": {
        "LayoutDuration": 6.883,
        "RecalcStyleDuration": 3.973,
        "ScriptDuration": 0.033,
        "TaskDuration": 54.358,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-render"
    },
    "unchanged-hot-render": {
      "action": "same-render",
      "sync_js_ms": 42.5,
      "to_two_raf_ms": 163.90000000037253,
      "post_sync_to_two_raf_ms": 121.40000000037253,
      "calls": {
        "paintCatTabs": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "buildNav": {
          "count": 0,
          "ms": 0,
          "cache_hits": 1
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 42.5
        }
      },
      "html": {
        "catTabsInner": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": true,
      "retained_cat": false,
      "tab": "hot",
      "python_total_ms": 174.40470000110508,
      "cdp": {
        "LayoutDuration": 67.119,
        "RecalcStyleDuration": 22.928,
        "ScriptDuration": 0.024,
        "TaskDuration": 187.471,
        "LayoutCount": 1,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-hot-render"
    }
  }
}
```


## Raw evidence: baseline / batch 1

```json
{
  "browser": "157.0.4341.46",
  "source_sha256": "2c99898d2815f0c6755a90e8931b2f634d5ceeb97a0001f4bc2aced4e557d54a",
  "render_source_sha256": "a585ff941e718a2d1963d9e83815d22e1851bfae9c783a8e68f98ad4716167da",
  "synthetic_like_rows": 27000,
  "visible_batch_rows": 1,
  "mode": "baseline",
  "isolation": "AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted",
  "browser_launch_ms": 282.113,
  "cold": [
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 14.900000000372529
        },
        "buildNav": {
          "count": 1,
          "ms": 15.199999999254942
        },
        "buildStrip": {
          "count": 1,
          "ms": 67.59999999962747
        },
        "render": {
          "count": 1,
          "ms": 83.80000000074506
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 4738.199999999255,
        "navigationId": 1126,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 5.799999998882413,
        "domainLookupStart": 5.799999998882413,
        "domainLookupEnd": 5.799999998882413,
        "connectStart": 5.799999998882413,
        "secureConnectionStart": 0,
        "connectEnd": 5.799999998882413,
        "requestStart": 5.799999998882413,
        "responseStart": 567.4000000003725,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 567.4000000003725,
        "transferSize": 11010254,
        "encodedBodySize": 11009954,
        "decodedBodySize": 11009954,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 4681.4000000003725,
        "domContentLoadedEventStart": 4681.4000000003725,
        "domContentLoadedEventEnd": 4681.4000000003725,
        "domComplete": 4736.0999999996275,
        "loadEventStart": 4738.199999999255,
        "loadEventEnd": 4738.199999999255,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "high"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 816
        },
        {
          "name": "first-contentful-paint",
          "startTime": 816
        }
      ],
      "python_navigation_to_two_raf_ms": 4825.889,
      "cdp": {
        "LayoutDuration": 65.517,
        "RecalcStyleDuration": 6.042,
        "ScriptDuration": 1987.114,
        "TaskDuration": 4225.708,
        "LayoutCount": 4,
        "RecalcStyleCount": 10
      }
    }
  ],
  "groups": {
    "roundtrip": {
      "sync_js_ms": {
        "median": 38.7,
        "p95": 86.7,
        "min": 6.2,
        "max": 87.7
      },
      "to_two_raf_ms": {
        "median": 47.15,
        "p95": 89.9,
        "min": 9.4,
        "max": 96.6
      },
      "post_sync_to_two_raf_ms": {
        "median": 4.3,
        "p95": 11.8,
        "min": 1.6,
        "max": 12.3
      },
      "python_total_ms": {
        "median": 51.351,
        "p95": 92.879,
        "min": 11.954,
        "max": 99.076
      },
      "n": 20,
      "render": {
        "calls": 20,
        "total_ms": 863.4,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 20,
        "total_ms": 141.9,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 20,
        "total_ms": 711.1,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 20,
        "total_ms": 140.4,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.476,
      "cdp_RecalcStyleDuration_median": 0.899,
      "cdp_ScriptDuration_median": 0.025,
      "cdp_TaskDuration_median": 51.15,
      "cdp_LayoutCount_median": 2.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "same-tab": {
      "sync_js_ms": {
        "median": 0,
        "p95": 0,
        "min": 0,
        "max": 0
      },
      "to_two_raf_ms": {
        "median": 10.7,
        "p95": 11.1,
        "min": 10.1,
        "max": 11.1
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.7,
        "p95": 11.1,
        "min": 10.1,
        "max": 11.1
      },
      "python_total_ms": {
        "median": 13.716,
        "p95": 13.988,
        "min": 13.366,
        "max": 13.988
      },
      "n": 5,
      "render": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.0,
      "cdp_RecalcStyleDuration_median": 0.0,
      "cdp_ScriptDuration_median": 0.036,
      "cdp_TaskDuration_median": 1.145,
      "cdp_LayoutCount_median": 0,
      "cdp_RecalcStyleCount_median": 0
    },
    "unchanged-render": {
      "sync_js_ms": {
        "median": 92.2,
        "p95": 92.7,
        "min": 91.2,
        "max": 92.7
      },
      "to_two_raf_ms": {
        "median": 96.7,
        "p95": 100.2,
        "min": 93.9,
        "max": 100.2
      },
      "post_sync_to_two_raf_ms": {
        "median": 4.5,
        "p95": 8,
        "min": 2.7,
        "max": 8
      },
      "python_total_ms": {
        "median": 99.674,
        "p95": 102.846,
        "min": 97.988,
        "max": 102.846
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 459.8,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 68.3,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 388.9,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 67.6,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.378,
      "cdp_RecalcStyleDuration_median": 3.356,
      "cdp_ScriptDuration_median": 0.018,
      "cdp_TaskDuration_median": 100.706,
      "cdp_LayoutCount_median": 2,
      "cdp_RecalcStyleCount_median": 2
    },
    "unchanged-hot-render": {
      "sync_js_ms": {
        "median": 0.5,
        "p95": 0.6,
        "min": 0.4,
        "max": 0.6
      },
      "to_two_raf_ms": {
        "median": 10.7,
        "p95": 15,
        "min": 10.2,
        "max": 15
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.3,
        "p95": 14.6,
        "min": 9.7,
        "max": 14.6
      },
      "python_total_ms": {
        "median": 14.232,
        "p95": 18.131,
        "min": 12.881,
        "max": 18.131
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 2.4,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.6,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.591,
      "cdp_RecalcStyleDuration_median": 1.081,
      "cdp_ScriptDuration_median": 0.024,
      "cdp_TaskDuration_median": 3.996,
      "cdp_LayoutCount_median": 1,
      "cdp_RecalcStyleCount_median": 2
    }
  },
  "checks": [
    {
      "name": "large-library boot has one render and one visible batch",
      "passed": true
    },
    {
      "name": "switch retains single focus and correct card count",
      "passed": true
    },
    {
      "name": "same-tab selection performs no render or grid replacement",
      "passed": true
    },
    {
      "name": "browser runtime errors absent",
      "passed": true
    }
  ],
  "blocked_request_counts": {
    "http:fetch": 2,
    "http:image": 2
  },
  "errors": [],
  "units": "All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.",
  "budgets": "No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.",
  "representative_samples": {
    "roundtrip": {
      "action": "fav",
      "sync_js_ms": 7,
      "to_two_raf_ms": 14,
      "post_sync_to_two_raf_ms": 7,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.19999999925494194
        },
        "buildNav": {
          "count": 1,
          "ms": 0.30000000074505806
        },
        "buildStrip": {
          "count": 1,
          "ms": 6.099999999627471
        },
        "render": {
          "count": 1,
          "ms": 6.799999998882413
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "fav",
      "python_total_ms": 16.62910000050033,
      "cdp": {
        "LayoutDuration": 0.799,
        "RecalcStyleDuration": 0.767,
        "ScriptDuration": 0.073,
        "TaskDuration": 12.368,
        "LayoutCount": 3,
        "RecalcStyleCount": 2
      },
      "group": "roundtrip"
    },
    "same-tab": {
      "action": "like",
      "sync_js_ms": 0,
      "to_two_raf_ms": 11.099999999627471,
      "post_sync_to_two_raf_ms": 11.099999999627471,
      "calls": {},
      "html": {},
      "cards": 1,
      "focus_count": 1,
      "retained_card": true,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 13.843099999576225,
      "cdp": {
        "LayoutDuration": 0.0,
        "RecalcStyleDuration": 0.0,
        "ScriptDuration": 0.023,
        "TaskDuration": 0.942,
        "LayoutCount": 0,
        "RecalcStyleCount": 0
      },
      "group": "same-tab"
    },
    "unchanged-render": {
      "action": "same-render",
      "sync_js_ms": 92.69999999925494,
      "to_two_raf_ms": 95.40000000037253,
      "post_sync_to_two_raf_ms": 2.700000001117587,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 13.599999999627471
        },
        "buildNav": {
          "count": 1,
          "ms": 13.800000000745058
        },
        "buildStrip": {
          "count": 1,
          "ms": 78.5
        },
        "render": {
          "count": 1,
          "ms": 92.69999999925494
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 98.4124000005977,
      "cdp": {
        "LayoutDuration": 0.387,
        "RecalcStyleDuration": 1.646,
        "ScriptDuration": 0.016,
        "TaskDuration": 100.951,
        "LayoutCount": 2,
        "RecalcStyleCount": 2
      },
      "group": "unchanged-render"
    },
    "unchanged-hot-render": {
      "action": "same-render",
      "sync_js_ms": 0.40000000037252903,
      "to_two_raf_ms": 15,
      "post_sync_to_two_raf_ms": 14.599999999627471,
      "calls": {
        "paintCatTabs": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 0.40000000037252903
        }
      },
      "html": {
        "catTabsInner": {
          "writes": 1
        },
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": false,
      "tab": "hot",
      "python_total_ms": 18.13120000042545,
      "cdp": {
        "LayoutDuration": 0.809,
        "RecalcStyleDuration": 1.236,
        "ScriptDuration": 0.028,
        "TaskDuration": 4.726,
        "LayoutCount": 1,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-hot-render"
    }
  }
}
```


## Raw evidence: baseline / batch 600

```json
{
  "browser": "157.0.4341.46",
  "source_sha256": "2c99898d2815f0c6755a90e8931b2f634d5ceeb97a0001f4bc2aced4e557d54a",
  "render_source_sha256": "a585ff941e718a2d1963d9e83815d22e1851bfae9c783a8e68f98ad4716167da",
  "synthetic_like_rows": 27000,
  "visible_batch_rows": 600,
  "visible_limit": 0,
  "like_batch_count": 45,
  "mode": "baseline",
  "isolation": "AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted",
  "browser_launch_ms": 436.678,
  "cold": [
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "buildNav": {
          "count": 1,
          "ms": 0.599999999627471
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.5
        },
        "render": {
          "count": 1,
          "ms": 19.09999999962747
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2710,
        "navigationId": 4077,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 6.900000000372529,
        "domainLookupStart": 6.900000000372529,
        "domainLookupEnd": 6.900000000372529,
        "connectStart": 6.900000000372529,
        "secureConnectionStart": 0,
        "connectEnd": 6.900000000372529,
        "requestStart": 6.900000000372529,
        "responseStart": 571.3000000007451,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 571.4000000003725,
        "transferSize": 9049313,
        "encodedBodySize": 9049013,
        "decodedBodySize": 9049013,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2487.9000000003725,
        "domContentLoadedEventStart": 2487.9000000003725,
        "domContentLoadedEventEnd": 2488,
        "domComplete": 2708,
        "loadEventStart": 2710,
        "loadEventEnd": 2710,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 2656
        },
        {
          "name": "first-contentful-paint",
          "startTime": 2656
        }
      ],
      "python_navigation_to_two_raf_ms": 2843.614,
      "cdp": {
        "LayoutDuration": 127.401,
        "RecalcStyleDuration": 12.215,
        "ScriptDuration": 868.641,
        "TaskDuration": 2232.822,
        "LayoutCount": 78,
        "RecalcStyleCount": 80
      }
    }
  ],
  "groups": {
    "roundtrip": {
      "sync_js_ms": {
        "median": 29.3,
        "p95": 48.6,
        "min": 15.9,
        "max": 56.1
      },
      "to_two_raf_ms": {
        "median": 67.0,
        "p95": 226.5,
        "min": 44.2,
        "max": 287.4
      },
      "post_sync_to_two_raf_ms": {
        "median": 32.4,
        "p95": 203.1,
        "min": 20.7,
        "max": 238.8
      },
      "python_total_ms": {
        "median": 76.66,
        "p95": 231.157,
        "min": 51.534,
        "max": 291.249
      },
      "n": 20,
      "render": {
        "calls": 20,
        "total_ms": 612.8,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 20,
        "total_ms": 1.7,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 20,
        "total_ms": 1.6,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 20,
        "total_ms": 0.4,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 7.254,
      "cdp_RecalcStyleDuration_median": 5.521,
      "cdp_ScriptDuration_median": 0.03,
      "cdp_TaskDuration_median": 79.751,
      "cdp_LayoutCount_median": 3.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "same-tab": {
      "sync_js_ms": {
        "median": 0,
        "p95": 0,
        "min": 0,
        "max": 0
      },
      "to_two_raf_ms": {
        "median": 9.7,
        "p95": 10.3,
        "min": 9.4,
        "max": 10.3
      },
      "post_sync_to_two_raf_ms": {
        "median": 9.7,
        "p95": 10.3,
        "min": 9.4,
        "max": 10.3
      },
      "python_total_ms": {
        "median": 12.913,
        "p95": 13.642,
        "min": 12.872,
        "max": 13.642
      },
      "n": 5,
      "render": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.0,
      "cdp_RecalcStyleDuration_median": 0.809,
      "cdp_ScriptDuration_median": 0.032,
      "cdp_TaskDuration_median": 5.095,
      "cdp_LayoutCount_median": 0,
      "cdp_RecalcStyleCount_median": 2
    },
    "unchanged-render": {
      "sync_js_ms": {
        "median": 27,
        "p95": 28.2,
        "min": 24.9,
        "max": 28.2
      },
      "to_two_raf_ms": {
        "median": 47.6,
        "p95": 49,
        "min": 45.4,
        "max": 49
      },
      "post_sync_to_two_raf_ms": {
        "median": 20.8,
        "p95": 21.8,
        "min": 20.4,
        "max": 21.8
      },
      "python_total_ms": {
        "median": 50.357,
        "p95": 52.741,
        "min": 47.956,
        "max": 52.741
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 133.4,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0.5,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0.4,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 5.498,
      "cdp_RecalcStyleDuration_median": 3.483,
      "cdp_ScriptDuration_median": 0.02,
      "cdp_TaskDuration_median": 49.633,
      "cdp_LayoutCount_median": 3,
      "cdp_RecalcStyleCount_median": 3
    },
    "unchanged-hot-render": {
      "sync_js_ms": {
        "median": 41,
        "p95": 45.3,
        "min": 36.6,
        "max": 45.3
      },
      "to_two_raf_ms": {
        "median": 164.2,
        "p95": 202.2,
        "min": 156.9,
        "max": 202.2
      },
      "post_sync_to_two_raf_ms": {
        "median": 125.9,
        "p95": 156.9,
        "min": 120.3,
        "max": 156.9
      },
      "python_total_ms": {
        "median": 170.015,
        "p95": 205.386,
        "min": 162.65,
        "max": 205.386
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 202.9,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0.2,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 70.025,
      "cdp_RecalcStyleDuration_median": 23.049,
      "cdp_ScriptDuration_median": 0.025,
      "cdp_TaskDuration_median": 175.375,
      "cdp_LayoutCount_median": 1,
      "cdp_RecalcStyleCount_median": 1
    }
  },
  "checks": [
    {
      "name": "large-library boot has one render and one visible batch",
      "passed": true
    },
    {
      "name": "switch retains single focus and correct card count",
      "passed": true
    },
    {
      "name": "same-tab selection performs no render or grid replacement",
      "passed": true
    },
    {
      "name": "browser runtime errors absent",
      "passed": true
    }
  ],
  "blocked_request_counts": {
    "http:fetch": 2,
    "http:image": 2
  },
  "errors": [],
  "units": "All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.",
  "budgets": "No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.",
  "representative_samples": {
    "roundtrip": {
      "action": "fav",
      "sync_js_ms": 20.199999999254942,
      "to_two_raf_ms": 82.5,
      "post_sync_to_two_raf_ms": 62.30000000074506,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 20
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "fav",
      "python_total_ms": 85.4155000015453,
      "cdp": {
        "LayoutDuration": 6.901,
        "RecalcStyleDuration": 5.951,
        "ScriptDuration": 0.045,
        "TaskDuration": 104.215,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "roundtrip"
    },
    "same-tab": {
      "action": "like",
      "sync_js_ms": 0,
      "to_two_raf_ms": 9.400000000372529,
      "post_sync_to_two_raf_ms": 9.400000000372529,
      "calls": {},
      "html": {},
      "cards": 600,
      "focus_count": 1,
      "retained_card": true,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 12.872400000560447,
      "cdp": {
        "LayoutDuration": 0.0,
        "RecalcStyleDuration": 0.909,
        "ScriptDuration": 0.034,
        "TaskDuration": 6.731,
        "LayoutCount": 0,
        "RecalcStyleCount": 2
      },
      "group": "same-tab"
    },
    "unchanged-render": {
      "action": "same-render",
      "sync_js_ms": 24.90000000037253,
      "to_two_raf_ms": 45.40000000037253,
      "post_sync_to_two_raf_ms": 20.5,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildNav": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "render": {
          "count": 1,
          "ms": 24.799999998882413
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 47.955500000171014,
      "cdp": {
        "LayoutDuration": 4.667,
        "RecalcStyleDuration": 3.483,
        "ScriptDuration": 0.021,
        "TaskDuration": 47.244,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-render"
    },
    "unchanged-hot-render": {
      "action": "same-render",
      "sync_js_ms": 38.20000000111759,
      "to_two_raf_ms": 164.10000000149012,
      "post_sync_to_two_raf_ms": 125.90000000037253,
      "calls": {
        "paintCatTabs": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 38.20000000111759
        }
      },
      "html": {
        "catTabsInner": {
          "writes": 1
        },
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": false,
      "tab": "hot",
      "python_total_ms": 166.74369999964256,
      "cdp": {
        "LayoutDuration": 70.025,
        "RecalcStyleDuration": 23.049,
        "ScriptDuration": 0.043,
        "TaskDuration": 171.671,
        "LayoutCount": 1,
        "RecalcStyleCount": 2
      },
      "group": "unchanged-hot-render"
    }
  }
}
```


## Raw evidence: navigation-node-cache-hypothesis-probe / batch 600

```json
{
  "browser": "157.0.4341.46",
  "source_sha256": "2c99898d2815f0c6755a90e8931b2f634d5ceeb97a0001f4bc2aced4e557d54a",
  "render_source_sha256": "a585ff941e718a2d1963d9e83815d22e1851bfae9c783a8e68f98ad4716167da",
  "synthetic_like_rows": 27000,
  "visible_batch_rows": 600,
  "visible_limit": 0,
  "like_batch_count": 45,
  "mode": "navigation-node-cache-hypothesis-probe",
  "isolation": "AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted",
  "browser_launch_ms": 521.545,
  "cold": [
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildNav": {
          "count": 1,
          "ms": 0.30000000074505806
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.5
        },
        "render": {
          "count": 1,
          "ms": 18
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2425,
        "navigationId": 8643,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 6.400000000372529,
        "domainLookupStart": 6.400000000372529,
        "domainLookupEnd": 6.400000000372529,
        "connectStart": 6.400000000372529,
        "secureConnectionStart": 0,
        "connectEnd": 6.400000000372529,
        "requestStart": 6.400000000372529,
        "responseStart": 521.1999999992549,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 521.1999999992549,
        "transferSize": 9050053,
        "encodedBodySize": 9049753,
        "decodedBodySize": 9049753,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2358,
        "domContentLoadedEventStart": 2358,
        "domContentLoadedEventEnd": 2358,
        "domComplete": 2422.800000000745,
        "loadEventStart": 2425,
        "loadEventEnd": 2425,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 776
        },
        {
          "name": "first-contentful-paint",
          "startTime": 776
        }
      ],
      "python_navigation_to_two_raf_ms": 2547.499,
      "cdp": {
        "LayoutDuration": 127.4,
        "RecalcStyleDuration": 15.039,
        "ScriptDuration": 821.872,
        "TaskDuration": 1988.074,
        "LayoutCount": 79,
        "RecalcStyleCount": 84
      }
    }
  ],
  "groups": {
    "roundtrip": {
      "sync_js_ms": {
        "median": 28.2,
        "p95": 39,
        "min": 17.8,
        "max": 40
      },
      "to_two_raf_ms": {
        "median": 55.45,
        "p95": 199.1,
        "min": 45.8,
        "max": 219.6
      },
      "post_sync_to_two_raf_ms": {
        "median": 24.55,
        "p95": 160.1,
        "min": 19.4,
        "max": 197.1
      },
      "python_total_ms": {
        "median": 58.982,
        "p95": 202.95,
        "min": 49.559,
        "max": 225.018
      },
      "n": 20,
      "render": {
        "calls": 20,
        "total_ms": 562.3,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 2,
        "total_ms": 0.2,
        "cache_hits": 18
      },
      "buildStrip": {
        "calls": 20,
        "total_ms": 2.0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 2,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 6.631,
      "cdp_RecalcStyleDuration_median": 4.894,
      "cdp_ScriptDuration_median": 0.031,
      "cdp_TaskDuration_median": 61.776,
      "cdp_LayoutCount_median": 3.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "same-tab": {
      "sync_js_ms": {
        "median": 0,
        "p95": 0,
        "min": 0,
        "max": 0
      },
      "to_two_raf_ms": {
        "median": 10.6,
        "p95": 12.7,
        "min": 10.2,
        "max": 12.7
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.6,
        "p95": 12.7,
        "min": 10.2,
        "max": 12.7
      },
      "python_total_ms": {
        "median": 13.141,
        "p95": 15.272,
        "min": 12.831,
        "max": 15.272
      },
      "n": 5,
      "render": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.0,
      "cdp_RecalcStyleDuration_median": 0.613,
      "cdp_ScriptDuration_median": 0.023,
      "cdp_TaskDuration_median": 4.885,
      "cdp_LayoutCount_median": 0,
      "cdp_RecalcStyleCount_median": 2
    },
    "unchanged-render": {
      "sync_js_ms": {
        "median": 24.6,
        "p95": 25.4,
        "min": 23.8,
        "max": 25.4
      },
      "to_two_raf_ms": {
        "median": 43.7,
        "p95": 43.9,
        "min": 41.7,
        "max": 43.9
      },
      "post_sync_to_two_raf_ms": {
        "median": 18.6,
        "p95": 19.7,
        "min": 17.9,
        "max": 19.7
      },
      "python_total_ms": {
        "median": 46.127,
        "p95": 46.68,
        "min": 44.051,
        "max": 46.68
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 122.8,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 5
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.8,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 4.515,
      "cdp_RecalcStyleDuration_median": 2.946,
      "cdp_ScriptDuration_median": 0.021,
      "cdp_TaskDuration_median": 45.287,
      "cdp_LayoutCount_median": 3,
      "cdp_RecalcStyleCount_median": 3
    },
    "unchanged-hot-render": {
      "sync_js_ms": {
        "median": 45.8,
        "p95": 47.5,
        "min": 39.1,
        "max": 47.5
      },
      "to_two_raf_ms": {
        "median": 199.5,
        "p95": 246,
        "min": 169.9,
        "max": 246
      },
      "post_sync_to_two_raf_ms": {
        "median": 152,
        "p95": 200.2,
        "min": 130.8,
        "max": 200.2
      },
      "python_total_ms": {
        "median": 206.536,
        "p95": 248.815,
        "min": 176.344,
        "max": 248.815
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 217.5,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 5
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.3,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.7,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 79.216,
      "cdp_RecalcStyleDuration_median": 23.908,
      "cdp_ScriptDuration_median": 0.032,
      "cdp_TaskDuration_median": 211.54,
      "cdp_LayoutCount_median": 1,
      "cdp_RecalcStyleCount_median": 1
    }
  },
  "checks": [
    {
      "name": "large-library boot has one render and one visible batch",
      "passed": true
    },
    {
      "name": "switch retains single focus and correct card count",
      "passed": true
    },
    {
      "name": "same-tab selection performs no render or grid replacement",
      "passed": true
    },
    {
      "name": "browser runtime errors absent",
      "passed": true
    }
  ],
  "blocked_request_counts": {
    "http:fetch": 2,
    "http:image": 2
  },
  "errors": [],
  "units": "All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.",
  "budgets": "No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.",
  "representative_samples": {
    "roundtrip": {
      "action": "fav",
      "sync_js_ms": 19.399999998509884,
      "to_two_raf_ms": 80.69999999925494,
      "post_sync_to_two_raf_ms": 61.30000000074506,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0.10000000149011612
        },
        "buildStrip": {
          "count": 1,
          "ms": 0
        },
        "render": {
          "count": 1,
          "ms": 19.299999998882413
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "fav",
      "python_total_ms": 83.52630000081263,
      "cdp": {
        "LayoutDuration": 6.653,
        "RecalcStyleDuration": 4.574,
        "ScriptDuration": 0.033,
        "TaskDuration": 101.938,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "roundtrip"
    },
    "same-tab": {
      "action": "like",
      "sync_js_ms": 0,
      "to_two_raf_ms": 12.699999999254942,
      "post_sync_to_two_raf_ms": 12.699999999254942,
      "calls": {},
      "html": {},
      "cards": 600,
      "focus_count": 1,
      "retained_card": true,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 15.272000000550179,
      "cdp": {
        "LayoutDuration": 0.0,
        "RecalcStyleDuration": 0.537,
        "ScriptDuration": 0.026,
        "TaskDuration": 4.459,
        "LayoutCount": 0,
        "RecalcStyleCount": 2
      },
      "group": "same-tab"
    },
    "unchanged-render": {
      "action": "same-render",
      "sync_js_ms": 25,
      "to_two_raf_ms": 43.69999999925494,
      "post_sync_to_two_raf_ms": 18.699999999254942,
      "calls": {
        "buildNav": {
          "count": 0,
          "ms": 0,
          "cache_hits": 1
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "render": {
          "count": 1,
          "ms": 25
        }
      },
      "html": {
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 46.56849999992119,
      "cdp": {
        "LayoutDuration": 4.515,
        "RecalcStyleDuration": 3.252,
        "ScriptDuration": 0.021,
        "TaskDuration": 45.942,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-render"
    },
    "unchanged-hot-render": {
      "action": "same-render",
      "sync_js_ms": 47.5,
      "to_two_raf_ms": 199.5,
      "post_sync_to_two_raf_ms": 152,
      "calls": {
        "paintCatTabs": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildNav": {
          "count": 0,
          "ms": 0,
          "cache_hits": 1
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "render": {
          "count": 1,
          "ms": 47.5
        }
      },
      "html": {
        "catTabsInner": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 600,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": true,
      "retained_cat": false,
      "tab": "hot",
      "python_total_ms": 209.0053000010812,
      "cdp": {
        "LayoutDuration": 87.261,
        "RecalcStyleDuration": 25.249,
        "ScriptDuration": 0.019,
        "TaskDuration": 216.761,
        "LayoutCount": 1,
        "RecalcStyleCount": 3
      },
      "group": "unchanged-hot-render"
    }
  }
}
```


## Raw evidence: visible-card-limit-hypothesis-probe / batch 600

```json
{
  "browser": "157.0.4341.46",
  "source_sha256": "2c99898d2815f0c6755a90e8931b2f634d5ceeb97a0001f4bc2aced4e557d54a",
  "render_source_sha256": "a585ff941e718a2d1963d9e83815d22e1851bfae9c783a8e68f98ad4716167da",
  "synthetic_like_rows": 27000,
  "visible_batch_rows": 600,
  "visible_limit": 1,
  "like_batch_count": 45,
  "mode": "visible-card-limit-hypothesis-probe",
  "isolation": "AST literal only; disposable nonpersistent Edge context; route intercept before navigation; all nonfixture requests aborted",
  "browser_launch_ms": 299.685,
  "cold": [
    {
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildNav": {
          "count": 1,
          "ms": 0.3999999985098839
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.30000000074505806
        },
        "render": {
          "count": 1,
          "ms": 1.800000000745058
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "tab": "like",
      "focus_count": 1,
      "navigation": {
        "name": "http://bridge-render.fixture.test/",
        "entryType": "navigation",
        "startTime": 0,
        "duration": 2445.4000000003725,
        "navigationId": 9118,
        "initiatorType": "navigation",
        "deliveryType": "",
        "nextHopProtocol": "",
        "renderBlockingStatus": "non-blocking",
        "contentType": "text/html",
        "contentEncoding": "",
        "workerStart": 0,
        "workerRouterEvaluationStart": 0,
        "workerCacheLookupStart": 0,
        "workerMatchedSourceType": "",
        "workerFinalSourceType": "",
        "redirectStart": 0,
        "redirectEnd": 0,
        "fetchStart": 6.5,
        "domainLookupStart": 6.5,
        "domainLookupEnd": 6.5,
        "connectStart": 6.5,
        "secureConnectionStart": 0,
        "connectEnd": 6.5,
        "requestStart": 6.5,
        "responseStart": 518.4000000003725,
        "firstInterimResponseStart": 0,
        "finalResponseHeadersStart": 0,
        "responseEnd": 518.5,
        "transferSize": 9049415,
        "encodedBodySize": 9049115,
        "decodedBodySize": 9049115,
        "responseStatus": 200,
        "serverTiming": [],
        "unloadEventStart": 0,
        "unloadEventEnd": 0,
        "domInteractive": 2404,
        "domContentLoadedEventStart": 2404,
        "domContentLoadedEventEnd": 2404.0999999996275,
        "domComplete": 2443.199999999255,
        "loadEventStart": 2445.4000000003725,
        "loadEventEnd": 2445.4000000003725,
        "type": "navigate",
        "redirectCount": 0,
        "activationStart": 0,
        "criticalCHRestart": 0,
        "notRestoredReasons": null,
        "confidence": {
          "randomizedTriggerRate": 0.4994798,
          "value": "low"
        }
      },
      "paints": [
        {
          "name": "first-paint",
          "startTime": 820
        },
        {
          "name": "first-contentful-paint",
          "startTime": 820
        }
      ],
      "python_navigation_to_two_raf_ms": 2497.071,
      "cdp": {
        "LayoutDuration": 117.77,
        "RecalcStyleDuration": 5.451,
        "ScriptDuration": 830.655,
        "TaskDuration": 1941.294,
        "LayoutCount": 4,
        "RecalcStyleCount": 10
      }
    }
  ],
  "groups": {
    "roundtrip": {
      "sync_js_ms": {
        "median": 0.6,
        "p95": 0.8,
        "min": 0.4,
        "max": 0.8
      },
      "to_two_raf_ms": {
        "median": 10.0,
        "p95": 13.1,
        "min": 9.2,
        "max": 26.1
      },
      "post_sync_to_two_raf_ms": {
        "median": 9.45,
        "p95": 12.4,
        "min": 8.6,
        "max": 25.4
      },
      "python_total_ms": {
        "median": 13.17,
        "p95": 16.59,
        "min": 12.606,
        "max": 29.098
      },
      "n": 20,
      "render": {
        "calls": 20,
        "total_ms": 11.4,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 20,
        "total_ms": 1.9,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 20,
        "total_ms": 1.6,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.5,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 20,
        "total_ms": 0.9,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.733,
      "cdp_RecalcStyleDuration_median": 1.089,
      "cdp_ScriptDuration_median": 0.033,
      "cdp_TaskDuration_median": 4.777,
      "cdp_LayoutCount_median": 3.0,
      "cdp_RecalcStyleCount_median": 3.0
    },
    "same-tab": {
      "sync_js_ms": {
        "median": 0,
        "p95": 0,
        "min": 0,
        "max": 0
      },
      "to_two_raf_ms": {
        "median": 10.5,
        "p95": 10.9,
        "min": 9.1,
        "max": 10.9
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.5,
        "p95": 10.9,
        "min": 9.1,
        "max": 10.9
      },
      "python_total_ms": {
        "median": 13.248,
        "p95": 13.724,
        "min": 12.05,
        "max": 13.724
      },
      "n": 5,
      "render": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.0,
      "cdp_RecalcStyleDuration_median": 0.0,
      "cdp_ScriptDuration_median": 0.047,
      "cdp_TaskDuration_median": 1.15,
      "cdp_LayoutCount_median": 0,
      "cdp_RecalcStyleCount_median": 0
    },
    "unchanged-render": {
      "sync_js_ms": {
        "median": 0.7,
        "p95": 0.8,
        "min": 0.4,
        "max": 0.8
      },
      "to_two_raf_ms": {
        "median": 10.8,
        "p95": 11.1,
        "min": 8.3,
        "max": 11.1
      },
      "post_sync_to_two_raf_ms": {
        "median": 10.1,
        "p95": 10.4,
        "min": 7.5,
        "max": 10.4
      },
      "python_total_ms": {
        "median": 13.634,
        "p95": 14.165,
        "min": 12.603,
        "max": 14.165
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 3.3,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0.5,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.9,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 0,
        "total_ms": 0,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0.2,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.537,
      "cdp_RecalcStyleDuration_median": 0.291,
      "cdp_ScriptDuration_median": 0.039,
      "cdp_TaskDuration_median": 3.246,
      "cdp_LayoutCount_median": 2,
      "cdp_RecalcStyleCount_median": 2
    },
    "unchanged-hot-render": {
      "sync_js_ms": {
        "median": 0.4,
        "p95": 0.7,
        "min": 0.4,
        "max": 0.7
      },
      "to_two_raf_ms": {
        "median": 10.2,
        "p95": 10.6,
        "min": 10,
        "max": 10.6
      },
      "post_sync_to_two_raf_ms": {
        "median": 9.8,
        "p95": 10.2,
        "min": 9.3,
        "max": 10.2
      },
      "python_total_ms": {
        "median": 13.165,
        "p95": 13.728,
        "min": 12.913,
        "max": 13.728
      },
      "n": 5,
      "render": {
        "calls": 5,
        "total_ms": 2.4,
        "cache_hits": 0
      },
      "buildNav": {
        "calls": 5,
        "total_ms": 0.2,
        "cache_hits": 0
      },
      "buildStrip": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "paintCatTabs": {
        "calls": 5,
        "total_ms": 0.3,
        "cache_hits": 0
      },
      "navIndex": {
        "calls": 5,
        "total_ms": 0.1,
        "cache_hits": 0
      },
      "cdp_LayoutDuration_median": 0.536,
      "cdp_RecalcStyleDuration_median": 0.886,
      "cdp_ScriptDuration_median": 0.043,
      "cdp_TaskDuration_median": 4.084,
      "cdp_LayoutCount_median": 1,
      "cdp_RecalcStyleCount_median": 2
    }
  },
  "checks": [
    {
      "name": "large-library boot has one render and one visible batch",
      "passed": true
    },
    {
      "name": "switch retains single focus and correct card count",
      "passed": true
    },
    {
      "name": "same-tab selection performs no render or grid replacement",
      "passed": true
    },
    {
      "name": "browser runtime errors absent",
      "passed": true
    }
  ],
  "blocked_request_counts": {
    "http:fetch": 2,
    "http:image": 2
  },
  "errors": [],
  "units": "All Duration deltas and *_ms in milliseconds. CDP durations overlap JS and must not be added. Two rAF is a frame boundary proxy, not proof of compositor presentation. Python total includes protocol scheduling; launch is separate. Cold runs are new documents, not cold OS caches.",
  "budgets": "No arbitrary latency thresholds; structural assertions only. Compare distributions on same machine.",
  "representative_samples": {
    "roundtrip": {
      "action": "fav",
      "sync_js_ms": 0.7000000011175871,
      "to_two_raf_ms": 13.100000001490116,
      "post_sync_to_two_raf_ms": 12.400000000372529,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildNav": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "render": {
          "count": 1,
          "ms": 0.5
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "fav",
      "python_total_ms": 16.589800001383992,
      "cdp": {
        "LayoutDuration": 0.961,
        "RecalcStyleDuration": 1.274,
        "ScriptDuration": 0.039,
        "TaskDuration": 6.926,
        "LayoutCount": 3,
        "RecalcStyleCount": 3
      },
      "group": "roundtrip"
    },
    "same-tab": {
      "action": "like",
      "sync_js_ms": 0,
      "to_two_raf_ms": 10,
      "post_sync_to_two_raf_ms": 10,
      "calls": {},
      "html": {},
      "cards": 1,
      "focus_count": 1,
      "retained_card": true,
      "retained_year": true,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 13.724100001127226,
      "cdp": {
        "LayoutDuration": 0.0,
        "RecalcStyleDuration": 0.0,
        "ScriptDuration": 0.038,
        "TaskDuration": 1.539,
        "LayoutCount": 0,
        "RecalcStyleCount": 0
      },
      "group": "same-tab"
    },
    "unchanged-render": {
      "action": "same-render",
      "sync_js_ms": 0.7999999988824129,
      "to_two_raf_ms": 10.799999998882413,
      "post_sync_to_two_raf_ms": 10,
      "calls": {
        "navIndex": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "buildNav": {
          "count": 1,
          "ms": 0.19999999925494194
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.2000000011175871
        },
        "render": {
          "count": 1,
          "ms": 0.7999999988824129
        }
      },
      "html": {
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": true,
      "tab": "like",
      "python_total_ms": 13.634000000820379,
      "cdp": {
        "LayoutDuration": 0.573,
        "RecalcStyleDuration": 0.292,
        "ScriptDuration": 0.042,
        "TaskDuration": 3.246,
        "LayoutCount": 2,
        "RecalcStyleCount": 2
      },
      "group": "unchanged-render"
    },
    "unchanged-hot-render": {
      "action": "same-render",
      "sync_js_ms": 0.40000000037252903,
      "to_two_raf_ms": 10.599999999627471,
      "post_sync_to_two_raf_ms": 10.199999999254942,
      "calls": {
        "paintCatTabs": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "navIndex": {
          "count": 1,
          "ms": 0
        },
        "buildNav": {
          "count": 1,
          "ms": 0
        },
        "buildStrip": {
          "count": 1,
          "ms": 0.09999999962747097
        },
        "render": {
          "count": 1,
          "ms": 0.40000000037252903
        }
      },
      "html": {
        "catTabsInner": {
          "writes": 1
        },
        "sYears": {
          "writes": 1
        },
        "sQuarters": {
          "writes": 1
        },
        "strip": {
          "writes": 1
        },
        "grid": {
          "writes": 1
        }
      },
      "cards": 1,
      "focus_count": 1,
      "retained_card": false,
      "retained_year": false,
      "retained_cat": false,
      "tab": "hot",
      "python_total_ms": 13.602999999420717,
      "cdp": {
        "LayoutDuration": 0.625,
        "RecalcStyleDuration": 0.886,
        "ScriptDuration": 0.056,
        "TaskDuration": 4.109,
        "LayoutCount": 1,
        "RecalcStyleCount": 2
      },
      "group": "unchanged-hot-render"
    }
  }
}
```
