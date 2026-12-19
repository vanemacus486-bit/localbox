//! Process supervision with a private Job Object.
//!
//! Port of `BridgeApp.ResolverJob`. Every Python helper the host starts is put in
//! its own job with `KILL_ON_JOB_CLOSE`, so closing the window can never leave a
//! writer behind — including the real `pythonw` child that the venv launcher
//! spawns, which a plain `Child::kill` would miss.

use std::ffi::OsStr;
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};

use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, IsProcessInJob, JobObjectExtendedLimitInformation,
    SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows::Win32::System::Threading::{
    OpenProcess, CREATE_NO_WINDOW, CREATE_SUSPENDED, PROCESS_QUERY_LIMITED_INFORMATION,
};

/// A job object owning one supervised process tree.
pub struct Job {
    handle: HANDLE,
}

// The handle is only ever used from the thread that owns the host state, but the
// event loop moves the whole application state between callbacks. Sending the
// handle is sound: it is an opaque kernel handle, not thread-affine.
unsafe impl Send for Job {}

impl Job {
    pub fn new() -> Result<Job, String> {
        unsafe {
            let handle =
                CreateJobObjectW(None, None).map_err(|e| format!("无法创建进程作业对象：{e}"))?;
            let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let size = std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32;
            if let Err(err) = SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const std::ffi::c_void,
                size,
            ) {
                let _ = CloseHandle(handle);
                return Err(format!("无法配置进程作业对象：{err}"));
            }
            Ok(Job { handle })
        }
    }

    /// Start `program` hidden with `args`, in `cwd`, inside this job.
    ///
    /// The child is created suspended so it is assigned to the job before it can
    /// spawn anything of its own; otherwise a fast launcher could escape.
    pub fn spawn(&self, program: &Path, args: &[&OsStr], cwd: &Path) -> Result<Child, String> {
        let mut command = Command::new(program);
        command
            .args(args)
            .current_dir(cwd)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW.0 | CREATE_SUSPENDED.0);
        let child = command
            .spawn()
            .map_err(|e| format!("无法启动 {}：{e}", program.display()))?;

        unsafe {
            let process = HANDLE(child.as_raw_handle());
            if let Err(err) = AssignProcessToJobObject(self.handle, process) {
                let mut child = child;
                let _ = child.kill();
                return Err(format!("无法将子进程加入作业对象：{err}"));
            }
        }
        // tao/wry run on a GUI subsystem process, so the child stays headless even
        // without a console; resume now that the job assignment is in place.
        resume(child.id()).map_err(|e| format!("无法恢复子进程：{e}"))?;
        Ok(child)
    }

    /// Is `pid` a member of this job? Used to prove ownership before terminating.
    pub fn contains(&self, pid: u32) -> bool {
        if pid == 0 || self.handle.is_invalid() {
            return false;
        }
        unsafe {
            let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
                return false;
            };
            let mut member = windows::core::BOOL(0);
            let ok = IsProcessInJob(process, Some(self.handle), &mut member).is_ok();
            let _ = CloseHandle(process);
            ok && member.as_bool()
        }
    }

    pub fn terminate(&self) -> Result<(), String> {
        if self.handle.is_invalid() {
            return Ok(());
        }
        unsafe {
            TerminateJobObject(self.handle, 0).map_err(|e| format!("无法结束作业对象：{e}"))
        }
    }
}

impl Drop for Job {
    fn drop(&mut self) {
        if !self.handle.is_invalid() {
            // Closing the last handle kills every member (KILL_ON_JOB_CLOSE).
            unsafe {
                let _ = CloseHandle(self.handle);
            }
            self.handle = HANDLE::default();
        }
    }
}

/// Resume a process created with `CREATE_SUSPENDED`.
///
/// `std::process::Child` does not expose the primary thread handle, so the thread
/// id is not available either; instead of reimplementing `CreateProcess`, the
/// suspended flag is cleared through the documented "resume all threads" path of
/// the child's own thread list.
fn resume(pid: u32) -> Result<(), String> {
    use windows::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, Thread32First, Thread32Next, TH32CS_SNAPTHREAD, THREADENTRY32,
    };
    use windows::Win32::System::Threading::{OpenThread, ResumeThread, THREAD_SUSPEND_RESUME};

    unsafe {
        let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0).map_err(|e| e.to_string())?;
        let mut entry = THREADENTRY32 {
            dwSize: std::mem::size_of::<THREADENTRY32>() as u32,
            ..Default::default()
        };
        let mut resumed = false;
        if Thread32First(snapshot, &mut entry).is_ok() {
            loop {
                if entry.th32OwnerProcessID == pid {
                    if let Ok(thread) = OpenThread(THREAD_SUSPEND_RESUME, false, entry.th32ThreadID)
                    {
                        if ResumeThread(thread) != u32::MAX {
                            resumed = true;
                        }
                        let _ = CloseHandle(thread);
                    }
                }
                if Thread32Next(snapshot, &mut entry).is_err() {
                    break;
                }
            }
        }
        let _ = CloseHandle(snapshot);
        if resumed {
            Ok(())
        } else {
            Err("没有可恢复的线程".into())
        }
    }
}
