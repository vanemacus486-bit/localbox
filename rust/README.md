# Local Box · Rust 实现

和原来的 Python/C# 并行的 Rust 实现，共享同一份数据目录与前端资源，由 `LOCALBOX_ENGINE` 切换：

| 值 | 行为 |
| --- | --- |
| `auto`（默认） | 有 `rust/bin/` 下的二进制就用 Rust，否则回退 Python |
| `rust` | 强制 Rust；缺二进制直接报错，不静默回退 |
| `python` | 强制走原来的 Python/C# 实现 |

## 目录

- `crates/lb-core/`：账号路径、Python 兼容 JSON、原子发布、安全边界、私有凭据文件、跨进程账本锁
- `crates/lb-data/`：行规整、季度批次、回收站、分类规则/打分、移出账本、续播状态、分类规则编辑（`cdylib` 导出 `lb_call_v1` 供 Python 进程内调用）
- `crates/lb-build/`：页面重建（对应 `douyin_lib.py`）、首页资源拼装、进度图/版本图、页面升级（`refresh_bridge_page.py`）、封面下载
- `desktop/`：独立 Cargo 工程，WebView2 原生宿主（对应 `desktop/BridgeApp.cs`）

## 构建

```powershell
powershell -NoProfile -File .\rust\build.ps1 -Offline
```

产物复制到 `rust/bin/`：`lb-build.exe`、`lb_data.dll`、`LocalBoxRust.exe`、`WebView2Loader.dll`。根目录的 `LocalBox.exe` 不会被改动。

## 验证

```powershell
cargo test --release --locked --manifest-path rust/Cargo.toml
cargo test --release --locked --manifest-path rust/desktop/Cargo.toml
venv\Scripts\python.exe -B rust\check_build.py           # 合成库：Python/Rust 生成文件逐字节对比
venv\Scripts\python.exe -B rust\check_build.py --real-copy  # 真实元数据副本（临时目录）
venv\Scripts\python.exe -B rust\check_desktop.py         # 隔离库启动 Rust 桌面宿主（真实 WebView2）
```

## 与 Python 版的已知差异

- 封面下载用 `reqwest`（rustls），不再使用 `curl_cffi` 的 Chrome TLS 指纹
- 封面写入目录前先写临时文件再原子替换
- 桌面宿主没有旧版启动时的开场动画（splash）
