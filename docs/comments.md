# 播放器评论区

2026-11-25。播放器右侧传输控件后增加「评论区」，默认收起，不会仅因打开视频就请求评论。首次展开加载 20 条；可继续翻页、展开回复并单独翻页。根评论和每组回复各自保存游标与去重集合。失败保留已读内容，重试原游标；空中间页允许继续，游标不前进报错。单次请求 45 秒超时，底层沿用 HTTP 40 秒超时。

切作品、关闭播放器、收起评论面板取消旧请求，并通过作品 ID、当前账号/能力凭据和独立代次验证响应；即使请求库忽略取消、或 A → B → A，旧结果也会丢弃。评论正文、作者和地区全部用 `textContent` 写入，不嵌入远端 HTML、头像、链接或图片。仅展示文字评论；非文字内容显示占位说明。评论区获得焦点时，空格/Enter 激活按钮，方向键及字母键不触发换条、音量或播放模式；区外沿用原播放快捷键。切作品删除焦点所在评论时，焦点回到评论区按钮。

## 本地接口

接口位于既有账号隔离播放服务，必须先通过原有 Host/Origin/`X-Bridge-Token` 校验：

- `GET /comments?aweme_id=<数字ID>&cursor=0&count=20`
- `GET /comments/replies?aweme_id=<数字ID>&comment_id=<数字ID>&cursor=0&count=20`

`count` 为 1–50，游标为非负 64 位范围十进制整数；ID 复用既有校验器，重复参数拒绝。错误输入 HTTP 400，未授权沿用 HTTP 401。评论和回复共用最多4个上游请求槽，满额立即返回可重试的 `busy`，避免评论慢请求占满播放服务。业务错误返回 `{ok:false,err,msg}`，不转发上游响应、签名 URL、Cookie 或异常详情。前端只展示本地固定错误提示。

成功包含 `aweme_id`、`comment_id`、规范化 `comments`、字符串 `cursor`、布尔 `has_more`、`total`。单条仅含 `id`、`text`、`author`、`likes`、`created_at`、`location`、`reply_count`。评论不落盘、不跨账号缓存；无点赞、发评论、删评论或写登录资料的操作。

`bridge_comments.py` 复用 `bridge_play._auth()` 的所选账号 Cookie、HeaderBuilder、Params 与 a_bogus。根评论请求官方 comment/list，回复请求 comment/list/reply 并传 item_id/comment_id；回复按项目已有接口记录省略 query UIFID。评论不在既有 secsdk 受保护接口列表，直接发送带 a_bogus 的参数，避免 `signed_url` 再补入 UIFID。

## 旧页与桌面交付

`bridge_frontend.load_assets()` 加载 comments.js/comments.css；动态安装面板兼容保留旧 HTML shell。`bridge_accounts._page_inputs()` 把这两份资源加入缓存指纹，正常准备页面时升级旧页。沿用 `refresh_bridge_page.refresh` 的原子写、并发守卫、内嵌数据/BUILD/快照校验，不重建或抓取库。

正式宿主读取外部资源，无需重编。已有进程不热加载 Python 路由；本轮不关闭、不重启任何现有实例，下次正常服务启动后使用新路由。页面刷新本身不会升级已在运行的旧服务。

## 本轮验证

- `venv/Scripts/python.exe -m unittest test_comments test_startup_cache test_frontend_template test_security_offline test_resolver_lifecycle -v`：63 项通过。
- `venv/Scripts/python.exe test_comments_ui.py`：31 项 Edge 交互检查通过，无 pageerror。
- `venv/Scripts/python.exe test_comments_ui.py --desktop`：30 项正式 Bridge.exe 隔离 WebView2 检查通过，无 pageerror。复制现有正式 EXE 与运行依赖到临时目录，独立浏览资料；9021 无现有服务时提供短时 ping-only 冒烟夹具，结束关闭夹具。没有启动、重启或终止真实播放服务。
- 真实接口：当前所选账号只读请求评论首、次页，各 5 条，游标前进；同作品评论回复 3 条，`has_more=false`。脱敏报告 `_runs/comments/live.json` 仅记录数量、类型与成功状态，不含作品、用户、评论正文或凭据。没有扫码、改登录资料、执行库同步或遍历远端评论库。

浏览器及原生交互用合成响应，真实接口验证独立进行；没有宣称在用户现有运行窗口中完成新路由端到端验证。接口只返回当前会话可访问的内容，不保证等于抖音显示总数，也不保证长期不受上游访问策略影响。头像、表情贴图、图片评论和回复对象关系暂不展示。

测试和脱敏报告位于 `test_comments.py`、`test_comments_ui.py`、`_runs/comments/`。新测试已登记在 run_tests.py 的离线/桌面分组。并发保护另由 `test_comments_backend.py` 的3项检查覆盖，后端/安全/服务组合51项通过。

### 本轮另发现的既有账本问题

扩大回归中，并发移出记录用例曾出现 HTTP500。定向10轮中3轮复现，异常为 `os.replace(...tmp, exclude.json)` 的 WinError5（拒绝访问）；复现进程未导入评论模块。内存加载HEAD版本对照30轮未复现，但当前账本已有其他未提交改动，不能归因成纯环境问题。最终相同63项组合复测通过，不代表消除了间歇故障。本轮不扩大修改既有账本，该项单独登记待定位。
