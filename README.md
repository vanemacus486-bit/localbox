# Local Box — 本地视频库（原 Bridge，已改名）

把抖音的**收藏 / 喜欢**抓取镜像成**自己的一份本地视频库**：抖音只是数据来源，不再当管理界面。本地播放、搜索、批量管理、导出，全离线。

## 特性

- **本地库**：收藏与喜欢各成一批，封面本地化、按季/批次组织，断网也能翻库
- **播放**：本地播放与续播，进度记忆；评论区按需读取当前作品的评论（分页、展开回复、失败重试），只读不写
- **库工具**：多词 AND 搜索，按作者／时长／批次筛选，Ctrl／Shift 多选批量管理，导出 CSV／Markdown／独立 HTML
- **每日同步**：纯 HTTP 增量抓取，不弹浏览器；cookie 失效才开一次浏览器刷模板，限流自动阶梯等待
- **健康检查**：本地维护服务定期体检数据（索引、封面、批次），不自动删除原始作品
- **多账号隔离**：每个抖音账号独立数据目录、独立 SQLite 索引、独立浏览器 profile，互不串

## 隐私

本仓库**只含代码**。所有个人数据（收藏／喜欢条目、封面、播放记录、登录态）都不入库：

- `douyin_data/` 是数据目录，由 `.gitignore` 整体排除
- `.browser-profile/`、账号身份等登录态同样排除
- 首次运行会自动引导扫码登录，数据全部落在本机

## 快速开始（Windows）

前置：Python（建 venv）+ WebView2 runtime。

```powershell
# 1. 装依赖（venv、依赖包、tiktokbridge: 播放协议；幂等，可重复跑）
.\install.ps1

# 2. 跑测试
venv\Scripts\python.exe run_tests.py

# 3. 打开应用：双击根目录 LocalBox.exe
```

桌面应用入口：

- **直接用**：双击根目录 **`LocalBox.exe`**（需要本地 venv + WebView2 runtime；库与数据在 `douyin_data/`）
- **重新构建**：`powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\build.ps1 -Shortcut`（默认产物即 `LocalBox.exe`，见 [desktop/README.md](desktop/README.md)）

换电脑部署：先跑 `install.ps1`，三样不在 git 里的东西（venv、`tiktokbridge:` 协议注册表项、登录态）它会检查/修复。

## 数据流（一行版）

`douyin_fav_http.py`／`douyin_like_http.py` 增量抓列表 → `douyin_snapshot.py` 按季分桶 → `douyin_lib.py` 补封面并内嵌进页面 → `update.ps1`／`更新收藏.cmd` 串起整条更新链，`bridge_progress.py` 把进度编码进页面可见的图。抓取走 `douyin_signer/`（acrawler 签名 + 指纹），详见各模块文件头注释。

## 文档

- [库接口](docs/library-api.md) · [库工具](docs/library-tools.md) · [播放增强](docs/playback-tools.md)
- [评论功能说明](docs/comments.md) · [维护服务](docs/maintenance.md) · [测试分组](docs/test-tiers.md)
- [安全维护](docs/security-maintenance.md) · [安全验证记录](docs/security-validation.md)
- [本轮交付记录（2026-11-23）](docs/iteration-20261123.md) · [前端优化（2026-11-14）](docs/frontend-optimization-20261114.md)

## 测试

```powershell
venv\Scripts\python.exe run_tests.py            # 全量
venv\Scripts\python.exe run_tests.py --only test_startup_cache.py   # 单文件
```
