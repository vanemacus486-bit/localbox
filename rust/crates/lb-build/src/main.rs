use lb_build::{
    builder::{build, Options},
    refresh,
};
use lb_core::{ledger, paths::Scope, private};
use std::path::PathBuf;
use std::process::ExitCode;

fn run() -> Result<(), String> {
    let mut options = Options::default();
    let mut refresh_only = false;
    let mut write = false;
    let mut managed = false;
    let mut resize_covers = false;
    let mut dry_run = false;
    let mut json_output = false;
    let mut covers_override: Option<PathBuf> = None;
    let mut workers = 4usize;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--help" | "-h" => {
                println!("lb-build [--no-covers] [--force] [--max N] [--max-like N]\nlb-build --refresh [--write]\nlb-build --resize-covers [--covers DIR] [--dry-run] [--workers N] [--json]");
                return Ok(());
            }
            "--no-covers" => options.no_covers = true,
            "--force" => options.force = true,
            "--refresh" => refresh_only = true,
            "--write" => write = true,
            "--managed" => managed = true,
            "--resize-covers" => resize_covers = true,
            "--dry-run" => dry_run = true,
            "--json" => json_output = true,
            "--covers" => {
                let value = args.next().ok_or("--covers 需要目录参数")?;
                covers_override = Some(PathBuf::from(value));
            }
            "--workers" => {
                workers = args
                    .next()
                    .and_then(|s| s.parse::<usize>().ok())
                    .filter(|n| *n > 0)
                    .ok_or("并发数必须为正整数")?;
            }
            "--max" | "--max-like" => {
                let limit = args
                    .next()
                    .and_then(|s| s.parse::<usize>().ok())
                    .filter(|n| *n > 0)
                    .ok_or("每批上限必须为正整数")?;
                if arg == "--max" {
                    options.max = limit
                } else {
                    options.max_like = limit
                }
            }
            _ => return Err("不支持的构建参数".into()),
        }
    }
    if write && !refresh_only {
        return Err("--write 仅适用于 --refresh".into());
    }
    if resize_covers && (refresh_only || write) {
        return Err("--resize-covers 不能与 --refresh/--write 同用".into());
    }
    if dry_run && !resize_covers {
        return Err("--dry-run 仅适用于 --resize-covers".into());
    }
    let scope = Scope::from_env()?;
    if resize_covers {
        let covers = covers_override.unwrap_or_else(|| scope.data.join("covers"));
        let stats = lb_build::cover_optimize::migrate_covers(&covers, dry_run, workers);
        if json_output {
            let text = serde_json::to_string(&stats).map_err(|e| e.to_string())?;
            println!("{text}");
        } else if stats.dry_run {
            println!(
                "封面优化（试运行）: 扫描 {}，将缩放 {}，保持 {}，损坏保留 {}，失败 {}，忽略 {}",
                stats.scanned, stats.would_resize, stats.kept, stats.invalid, stats.failed, stats.ignored
            );
        } else {
            println!(
                "封面优化: 扫描 {}，缩放 {}（{} 字节 ≈ {:.1} MiB），保持 {}，损坏保留 {}，失败 {}，忽略 {}",
                stats.scanned,
                stats.resized,
                stats.saved,
                stats.saved as f64 / (1024.0 * 1024.0),
                stats.kept,
                stats.invalid,
                stats.failed,
                stats.ignored
            );
        }
        if !json_output {
            for line in &stats.errors {
                println!("  {line}");
            }
        }
        if stats.failed > 0 {
            return Err(format!("封面迁移有 {} 张失败（原件已保留）", stats.failed));
        }
        return Ok(());
    }
    if !scope.root.join("assets/frontend/bridge.html").is_file() {
        return Err("找不到 Local Box 前端资源".into());
    }
    // Managed callers hold the parent's cross-process operation lock. Standalone
    // writes acquire it here. Both modes serialize publication per account.
    let _op = if managed || (refresh_only && !write) {
        None
    } else {
        Some(ledger::operation_lock(&scope.home)?)
    };
    let result = if refresh_only {
        let _guard = if write {
            Some(ledger::build_lock(&scope.data)?)
        } else {
            None
        };
        refresh::refresh(&scope.root, &scope.data.join("Bridge.html"), write)?
    } else {
        private::prepare_local(&scope.data)?;
        build(&scope, options)?
    };
    println!("{result}");
    Ok(())
}
fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("Local Box 构建失败，{e}");
            ExitCode::FAILURE
        }
    }
}
