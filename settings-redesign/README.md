# 设置面板重做（参考 Reasonix STUDIO 那张设置页）

把 DSH Web 的设置弹窗从「800px 双栏 + 平铺导航」改成参考图那套语言：
全宽顶栏（标题 / 搜索 / 展开 / 关闭 Esc）+ 分组导航 + 卡片式内容 + 作用域脚注，
并且浅色、深色两套主题都跟 `--dsw-*` 令牌走，没有任何硬编码颜色。

![浅色 · 实机](shots/live-light.png)
![深色 · 实机](shots/live-dark.png)

## 交付物

| 路径 | 作用 |
| --- | --- |
| `core/dsp.css` | 重构样式（单一样式源，浅/深共用；深色只做两处微调） |
| `core/dsp-decorate.js` | 面板 DOM 装饰层：顶栏搬家、搜索、分组、卡片、自愈 |
| `_build_plugin.js` | 把上面两份合成插件浏览器半侧 `client.js` |
| `plugin/dsh-settings-pro/` | 可安装的 DSH 客户端插件（`client.js` 为构建产物） |
| `preview.html` | 独立预览页：浅/深切换、分区切换、搜索、展开都能点 |
| `build/tokens.css` | 从已装 DSH 主题插件抽出的真实设计令牌（浅色 `body` / 深色 `body[data-ds-dark-theme]`） |
| `build/original-settings.css` | 从 `dsh-client-ui-settings-general` 抽出的原始面板 CSS，预览页靠它复刻真实级联 |
| `shots/` | 浅色、深色、搜索、分区切换、展开态截图 |

## 实机验证（真 DSH 宿主，不是 mock）

`_live_check.py` 会建一个隔离 profile `zz-verify`（只装本插件，`node_modules` 复用 desktop 的），
用 `dsh --profile zz-verify --no-open --port 0` 起一个真宿主，Playwright 打开它打印的带 token URL，
在真界面里开设置、切主题、搜索、展开、切分区。最近一次结果：

```
dialogs：AnXs9G_panel  1122×562
state：styleTags 1 · hasHead true · hasSearch true · hasExpand true · hasKbd true
       display grid · gridTemplateAreas "head head" "nav body"
       groups 本轮执行 / 扩展 / 这台机器
       cardTitle 账号与余额 · cardDesc 登录状态、订阅与平台账单入口。 · foot 本机 · 已保存
dark attr: True（点「外观 → 深色」后 body[data-ds-dark-theme] 真的挂上）
light attr: False（点回「浅色」后摘掉）
account card: dsp-flat true（分区页自带卡片时外壳退成透明，bg rgba(0,0,0,0)）
search 模型 -> ['模型']      wide size [1554, 954]
after switch: {title: 通用设置, cards: 1, heads: 1}
problems: none
```

另外用 desktop profile 的 `package.json` + `cordis.patch.yml` 原样复制到临时 profile 跑
`--dump-config`：1401 行配置 exit 0，末尾含 `- id: ui-settings-pro / name: dsh-settings-pro`，
说明用户层的 insert 行不会把 desktop profile 拼坏。

`DSH_VERIFY_MODE=desktop python _live_check.py` 还会把这套 desktop 配置真的跑起来
（临时摘掉 dsh-pocket / ds-harness-remote / dsh-purge 三条，避免抢端口与「用户须知」遮罩），
确认真实导航就是这 5 项、分组落到三个标题下：

```
cells: 账号与余额 / 通用设置 / 模型 / 内置插件 / Agent 预设
groups: 本轮执行(模型, Agent 预设) · 扩展(内置插件) · 这台机器(账号与余额, 通用设置)
```

实机截图：`shots/live-light.png`（账号页）、`shots/live-dark.png`（深色 · 通用设置）、
`shots/live-general.png`、`shots/live-account-flat.png`（卡中卡已消除）、`shots/live-wide.png`（展开态）。

## 结构对照

参考图里的层次在这套实现里一一对应：

| 参考图 | 实现 |
| --- | --- |
| 顶部「设置」+ 搜索设置 + 展开 + 关闭 Esc | `.dsp-head`：标题文案从原 `navTitle` 读取（语种无关），搜索框 `Ctrl/⌘+F` 聚焦，`Esc` 清空；关闭按钮把原本 visually-hidden 的「关闭」文字放出来并挂 `Esc` 键帽 |
| 左栏分组（本轮执行 / 运行环境 / 记录与用量 / 这台机器） | `.dsp-group`：按分区名归类，固定顺序 **本轮执行 → 运行环境 → 扩展 → 记录与用量 → 这台机器 → 其他**（本机实际只用到其中三段）；只给导航项写 inline `order`，不搬动 React 节点 |
| 每行右侧的状态值（自动 / 2 个服务 / 全部放行…） | 未实现——本机没有可靠的实时数据源，不编造数值 |
| 卡片：标题 + 说明 + 选项 + `• 当前会话 · 立即生效` | `.dsp-card` / `.dsp-card-head` / `.dsp-card-desc` / `.dsp-card-foot`，标题取当前分区名，说明与脚注来自装饰层内置映射 |
| 展开（右上角图标） | `.dsp-wide`：面板铺到 `100vw-48 / 100vh-48`，偏好存 `localStorage[dsh-settings-pro:wide]` |
| 搜索设置… | 前端过滤导航项，命中组保留分组标题，全不命中显示「没有匹配的设置」 |

## 怎么工作

1. **样式**：`dsp.css` 用 `body [class*="_panel"]` 这类“类名包含”选择器，抗 hash 前缀变化，且特异性高于原模块 CSS，不靠 `!important`。
2. **装饰**：插件求值即挂一个 `body` 级 `MutationObserver`（合并到一帧一次），发现 `[role="dialog"][class*="_panel"]` 就装饰一次；面板内部再挂一个更细的 observer（导航项 class、options 子节点、卡片 body 子节点），分区切换、语言切换、React 重渲染后自动 `reconcile()`。
3. **不碰状态**：不改 React 状态、不改 Host 设置文档、不发任何请求；所有插桩节点都可被 `__dspTeardown()` 撤掉。
4. **幂等**：`data-dsp="1"` 标记 + `resetLeftovers()` 兜底，面板被克隆/复用也不会出现双顶栏、双卡片、重复分组标题。

## 安装（本机已执行）

```powershell
# 1. 插件产物
Copy-Item <repo>\settings-redesign\plugin\dsh-settings-pro $env:USERPROFILE\.dsh\plugins\ -Recurse

# 2. profile 依赖（DSH 全靠 node 解析找包）
#    在 .dsh\profiles\desktop\package.json 的 dependencies 里加：
#    "dsh-settings-pro": "file:../../plugins/dsh-settings-pro"
cd $env:USERPROFILE\.dsh\profiles\desktop
node <pnpm.mjs> install

# 3. 入队（.dsh\profiles\desktop\cordis.patch.yml 末尾）
- insert:
    - id: ui-settings-pro
      name: dsh-settings-pro
```

改配置后需要让 Loader 重新组装（重启桌面端最稳），然后刷新页面再打开设置。

## 回滚

```powershell
cd $env:USERPROFILE\.dsh\profiles\desktop
Copy-Item package.json.bak-settingspro-20261114-211328 package.json -Force
Copy-Item cordis.patch.yml.bak-settingspro-20261114-211328 cordis.patch.yml -Force
node <pnpm.mjs> install
```

只想临时停用：删掉 `cordis.patch.yml` 里那条 `- insert:`（`ui-settings-pro`），重启即可；插件文件留着不影响启动。

## 自检

```powershell
cd <repo>\settings-redesign
node _extract_theme.js       # 重新抽令牌（DSH 升级后令牌可能变）
node _extract_panel_css.js   # 重新抽原始面板 CSS
node _build_plugin.js        # 重新生成 client.js
python _shot_preview.py      # 预览页截图：浅色 / 深色 / 展开 / 搜索
python _test_plugin.py       # 端到端：假 ModuleLoader 加载 client.js，验 CSS 注入、
                             # 顶栏、搜索、展开、分区切换、关闭重开后的自愈
python _live_check.py        # 真宿主：起隔离 profile 的 dsh web，真界面里切主题、
                             # 搜索、展开、切分区，出 shots/live-*.png
```

`_test_plugin.py` 的断言输出（当前构建）：

```
loaded: dsh-settings-pro  styleTags: 1  hasHead: true  hasSearch: true
closeLabelVisible: true   hasKbd: true   card: true   panelWidth: 1122
groups: 本轮执行@5 扩展@105 这台机器@205
search 模型 -> ['模型']     wide width: 1554
after switch, card title: 内置插件     reopen: {heads:1, cards:1, groups:3}
problems: none
```

## 已知边界

- **分组靠文案识别**：`GROUP_RULES` 是正则表（已覆盖会话/预设/模型/工具权限/自动化/网络/远程/存储/插件/日志/记忆用量/账号/通用），DSH 改分区名要同步改表，否则落到「其他」。
- **说明文案是内置映射**：`DESC_RULES` 里没有的分区不显示说明行，脚注统一为「本机 · 已保存」。
- **卡片标题 = 分区名**：分区页内部的小标题（真实页面自己渲染的）保持不变。
- **卡中卡自动避让**：分区页若自己就在画「有边框 + 圆角 + 宽度过半」的块（`账号与余额` 就是这样），
  外壳自动加 `.dsp-flat` 退成透明，只留标题 / 说明 / 脚注。判定是运行时读 computed style，
  页面换了样式会自动重新判定。
- **DSH 大改面板结构**（类名去掉 `_panel`/`_navCell` 这类后缀）时装饰层会静默不生效，样式部分仍能兜住布局。
- **窄屏 < 900px** 自动收成图标导航条（`.dsp-group` 隐藏、标签隐藏）。

