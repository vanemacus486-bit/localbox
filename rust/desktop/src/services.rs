//! Local service lifecycle: account manager, play resolver, page preparation.
//!
//! Port of `EnsureAccountsAsync`, `EnsureResolverAsync`, `RunSetupAsync` and
//! `PrepareAccountPageAsync`. The rules kept verbatim:
//!
//! * A manager already listening is adopted **only** if its `/ping` reports this
//!   same home folder; another folder's service is an error, never reused.
//! * The resolver is adopted when `/ping` says `BridgePlay`, and ownership is
//!   decided by job membership so shutdown never kills a peer's resolver.
//! * `bridge_accounts.py prepare` runs before the page path is chosen, because
//!   preparing migrates the page and may change which account is active.
//!
//! Nothing here authenticates, signs, collects or contacts a remote host. The
//! only external processes are the project's own Python helpers.

use std::path::{Path, PathBuf};
use std::process::Child;
use std::time::{Duration, Instant};

use crate::http;
use crate::job::Job;
use crate::paths;

const PROBE_TIMEOUT: Duration = Duration::from_millis(900);
const POLL: Duration = Duration::from_millis(150);

/// Reading of the resolver's `/ping`.
pub struct ResolverState {
    pub pid: u32,
    pub owned: bool,
}

pub struct Services {
    root: PathBuf,
    python: PathBuf,
    resolver_job: Option<Job>,
    resolver_child: Option<Child>,
    account_job: Option<Job>,
    account_child: Option<Child>,
    pub port: u16,
    pub manager_port: u16,
    pub resolver: Option<ResolverState>,
    pub resolver_stopped: bool,
    started: bool,
}

impl Services {
    pub fn new(root: &Path) -> Services {
        Services {
            root: root.to_path_buf(),
            python: paths::python_exe(root),
            resolver_job: None,
            resolver_child: None,
            account_job: None,
            account_child: None,
            port: paths::port_from_env("BRIDGE_PORT", paths::DEFAULT_PORT),
            manager_port: paths::port_from_env("BRIDGE_MANAGER_PORT", paths::DEFAULT_MANAGER_PORT),
            resolver: None,
            resolver_stopped: false,
            started: false,
        }
    }

    /// Run `script` with `args`, hidden, inside its own job, bounded by `timeout`.
    ///
    /// Cancellation is checked between polls so a close request never waits out
    /// the whole timeout, and never leaves a writer behind.
    pub fn run_setup(
        &self,
        script: &str,
        args: &[&str],
        timeout: Duration,
        cancelled: &dyn Fn() -> bool,
    ) -> Result<(), String> {
        let path = self.root.join(script);
        if !path.is_file() {
            return Err(format!("缺少必需文件：{}", path.display()));
        }
        let job = Job::new()?;
        let mut argv: Vec<&std::ffi::OsStr> = vec![path.as_os_str()];
        argv.extend(args.iter().map(std::ffi::OsStr::new));
        let mut child = job.spawn(&self.python, &argv, &self.root)?;
        let start = Instant::now();
        loop {
            if cancelled() {
                let _ = child.kill();
                return Err("已取消".into());
            }
            match child.try_wait() {
                Ok(Some(status)) => {
                    if status.success() {
                        return Ok(());
                    }
                    return Err(format!("本地准备失败：{script}"));
                }
                Ok(None) => {}
                Err(err) => return Err(format!("本地准备异常：{script} ({err})")),
            }
            if start.elapsed() > timeout {
                let _ = child.kill();
                return Err(format!("本地准备超时：{script}"));
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    /// Choose the page to render: `prepare` first, then re-read the registry.
    pub fn prepare_page(&self, cancelled: &dyn Fn() -> bool) -> Result<PathBuf, String> {
        self.run_setup(
            "bridge_accounts.py",
            &["prepare"],
            Duration::from_secs(30),
            cancelled,
        )?;
        let page = paths::page_for(&self.root)?;
        if !page.is_file() {
            return Err(format!("缺少必需文件：{}", page.display()));
        }
        Ok(page)
    }

    /// Bring both services up. Idempotent: an already-ready resolver is adopted.
    pub fn ensure_ready(&mut self, cancelled: &dyn Fn() -> bool) -> Result<(), String> {
        self.ensure_accounts(cancelled)?;
        self.ensure_resolver(cancelled)?;
        self.started = true;
        Ok(())
    }

    fn ensure_accounts(&mut self, cancelled: &dyn Fn() -> bool) -> Result<(), String> {
        let expected_home = normalized_home(&self.root);
        // The C# host allowed up to 80 * 150 ms of retries (12 s) across the whole
        // start-up loop; keep the same budget.
        for attempt in 0..80 {
            if cancelled() {
                return Err("已取消".into());
            }
            if let Some(body) = http::manager_ping(self.manager_port, PROBE_TIMEOUT) {
                let ok = body.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
                let home = body
                    .get("home")
                    .and_then(|v| v.as_str())
                    .unwrap_or_default();
                if ok && normalized_home(Path::new(home)) == expected_home {
                    return Ok(());
                }
                return Err("账号服务属于另一个 Local Box 文件夹。".into());
            }
            if cancelled() {
                return Err("已取消".into());
            }
            if attempt == 0 {
                let stale = match self.account_child.as_mut() {
                    Some(child) => matches!(child.try_wait(), Ok(Some(_)) | Err(_)),
                    None => true,
                };
                if stale {
                    self.account_child = None;
                    self.account_job = None;
                    let job = Job::new()?;
                    let script = self.root.join("bridge_account_server.py");
                    if !script.is_file() {
                        return Err(format!("缺少必需文件：{}", script.display()));
                    }
                    let argv = [script.as_os_str()];
                    let child = job.spawn(&self.python, &argv, &self.root)?;
                    self.account_job = Some(job);
                    self.account_child = Some(child);
                }
            }
            std::thread::sleep(POLL);
        }
        Err(format!(
            "账号服务未能连接，请确认没有其他软件占用本地端口 {} 后重试。",
            self.manager_port
        ))
    }

    fn ensure_resolver(&mut self, cancelled: &dyn Fn() -> bool) -> Result<(), String> {
        if cancelled() {
            return Err("已取消".into());
        }
        if let Some(body) = http::resolver_ping(self.port, PROBE_TIMEOUT) {
            let pid = body.get("pid").and_then(|v| v.as_i64()).unwrap_or(0) as u32;
            let owned = pid > 0
                && self
                    .resolver_job
                    .as_ref()
                    .is_some_and(|job| job.contains(pid));
            self.resolver = Some(ResolverState { pid, owned });
            return Ok(());
        }
        if cancelled() {
            return Err("已取消".into());
        }

        // A previous launch still starting must not be duplicated.
        let stale = match self.resolver_child.as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(Some(_)) | Err(_)),
            None => true,
        };
        if stale {
            self.resolver_child = None;
            self.resolver_job = None;
            let script = self.root.join("play_resolve.py");
            if !script.is_file() {
                return Err(format!("缺少必需文件：{}", script.display()));
            }
            let job = Job::new()?;
            let argv = [script.as_os_str(), std::ffi::OsStr::new("--serve")];
            let child = job.spawn(&self.python, &argv, &self.root)?;
            self.resolver_job = Some(job);
            self.resolver_child = Some(child);
        }

        for _ in 0..60 {
            if cancelled() {
                return Err("已取消".into());
            }
            if let Some(body) = http::resolver_ping(self.port, PROBE_TIMEOUT) {
                let pid = body.get("pid").and_then(|v| v.as_i64()).unwrap_or(0) as u32;
                let owned = pid > 0
                    && self
                        .resolver_job
                        .as_ref()
                        .is_some_and(|job| job.contains(pid));
                self.resolver = Some(ResolverState { pid, owned });
                return Ok(());
            }
            // The venv launcher may exit while its pythonw child is still alive.
            std::thread::sleep(POLL);
        }
        Err(format!(
            "BridgePlay 解析服务未能在 127.0.0.1:{} 就绪。",
            self.port
        ))
    }

    /// Stop only a resolver this host started; a peer's service is left alone.
    pub fn shutdown(&mut self) {
        let mut stopped = false;
        if let (Some(job), Some(body)) = (
            self.resolver_job.as_ref(),
            http::resolver_ping(self.port, Duration::from_millis(400)),
        ) {
            let pid = body.get("pid").and_then(|v| v.as_i64()).unwrap_or(0) as u32;
            if pid > 0 && job.contains(pid) {
                if let Some(state) = self.resolver.as_mut() {
                    state.owned = true;
                    state.pid = pid;
                }
                stopped = job.terminate().is_ok();
                if !stopped {
                    if let Some(child) = self.resolver_child.as_mut() {
                        stopped = child.kill().is_ok();
                    }
                }
            }
        }
        self.resolver_stopped = stopped;

        if let Some(job) = self.resolver_job.take() {
            if let Some(child) = self.resolver_child.as_mut() {
                let _ = child.kill();
                let _ = child.wait();
            }
            drop(job); // KILL_ON_JOB_CLOSE also reaps a failed/partial launch.
        }
        self.resolver_child = None;

        if let Some(child) = self.account_child.as_mut() {
            let _ = child.kill();
            let _ = child.wait();
        }
        self.account_child = None;
        self.account_job = None;
    }
}

impl Drop for Services {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn normalized_home(path: &Path) -> String {
    let text = path.to_string_lossy().replace('/', "\\");
    text.trim_end_matches('\\').to_lowercase()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn missing_script_is_reported_not_ignored() {
        let dir = std::env::temp_dir().join(format!("lb-setup-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let services = Services::new(&dir);
        let err = services
            .run_setup("no_such_script.py", &[], Duration::from_millis(50), &|| {
                false
            })
            .unwrap_err();
        assert!(err.contains("缺少必需文件"), "{err}");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn home_comparison_ignores_case_and_separators() {
        assert_eq!(
            normalized_home(Path::new(r"C:\Users\Rem\Box\")),
            normalized_home(Path::new("c:/users/rem/box"))
        );
    }
}
