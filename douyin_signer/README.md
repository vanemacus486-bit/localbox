# douyin_signer —— 抖音请求签名的 vendored 副本

**来源**：[cv-cat/DouYin_Spider](https://github.com/cv-cat/DouYin_Spider)（3.3k★ / 878 fork）
**vendor 自**：master @ `fc8b9c2490a9561265425c26058290f01c064eda`（2026-10-08）
**vendor 日期**：2026-10-09

## 为什么需要它

抖音 `/aweme/v1/web/aweme/favorite/`（喜欢列表）要求三个签名：
`a_bogus`（每页都不同，覆盖了 query 参数）、`x-secsdk-web-signature`、`bd-ticket-guard-*`。
2026-10-07 我们在页面里找不到可复用的签名器，只能让浏览器滚动；这个项目把三者都做成了
**纯 Python**（不依赖 Node），所以喜欢列表也能像收藏一样纯 HTTP 翻页、任意跳游标。

## 这里有什么（只拷了签名/指纹链路，没拷它的爬虫、直播、创作者模块）

| 文件 | 作用 |
| --- | --- |
| `utils/secsdk_web_sign.py` | `x-secsdk-web-signature`：`md5("{uifid}_{ts}_A96D855A08C0A9707F8BEF0D9A527E4E_{规范化query}")` |
| `utils/ab_pure.py` `utils/acrawler.py` | `a_bogus`（acrawler 的 VM 资源在 `utils/acrawler_runtime/`） |
| `utils/xbogus_pure.py` `utils/sm3.py` `utils/strdata_pure.py` | 辅助签名原语 |
| `utils/mstoken.py` + `mstoken*.json` | `msToken`（含换取逻辑与设备档案） |
| `utils/bd_ticket.py` | `bd-ticket-guard-*`（只读接口用不到，写接口要） |
| `utils/dtrait*.py` `dtrait_profile.json` | `x-tt-session-dtrait`（**写**接口要；只用只读时不用） |
| `utils/fingerprint.py` | 浏览器指纹档（UA / 屏幕 / 核心数等公共 query 参数） |
| `utils/http_client.py` | 统一出口：curl_cffi 冒充 Chrome 的 TLS/HTTP2 指纹 |
| `builder/header.py` `builder/params.py` | 请求头/公共参数构造 + `signed_url()` |
| `utils/dy_util.py` | `trans_cookies` / `generate_a_bogus` / `generate_webid` 等入口 |

**没拷的**：`dy_apis/`、`dy_live/`、`main.py`、`builder/auth.py`（它 import `dy_apis`，
会拖进 bs4/protobuf/static 一整套）。所以调用方自己做两件事：cookie 串转 dict
（`utils.dy_util.trans_cookies`）和一个只满足 Params/Header 需要的 auth 壳
（见 `douyin_like_http.py` 里的 `Auth`）。

## 依赖

Bridge 的 venv 里额外装了 **`cryptography`**（指纹档）和 **`ecdsa`**（bd_ticket 模块 import，
即使只读路径不用它也会被 import）。其余只用 curl_cffi + 标准库。

## 怎么同步上游

```
curl -sL -o master.tar.gz https://codeload.github.com/cv-cat/DouYin_Spider/tar.gz/refs/heads/master
tar xzf master.tar.gz
cp DouYin_Spider-master/builder/{header,params}.py douyin_signer/builder/
cp DouYin_Spider-master/utils/{dy_util,ab_pure,acrawler,sm3,strdata_pure,xbogus_pure,secsdk_web_sign,mstoken,fingerprint,http_client,bd_ticket,dtrait,dtrait_features,dtrait_profile}.py douyin_signer/utils/
cp DouYin_Spider-master/utils/*.json douyin_signer/utils/
cp -r DouYin_Spider-master/utils/acrawler_runtime douyin_signer/utils/
```
（GitHub git-clone 在本机被重置，用 codeload 直连可用。）

**上游更新后先跑 `douyin_like_http.py --dry` 再跑一次增量**，确认没被改坏。
签名器整体失效的退路是 `douyin_like.py`（浏览器滚动版，慢但一定行）。
