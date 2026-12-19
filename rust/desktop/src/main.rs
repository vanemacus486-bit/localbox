#![windows_subsystem = "windows"]
mod chrome;
mod http;
mod job;
mod page;
mod paths;
mod services;

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc, Mutex,
    },
    time::{Duration, Instant},
};
use tao::{
    dpi::LogicalSize,
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy},
    platform::windows::{IconExtWindows, WindowBuilderExtWindows},
    window::{Fullscreen, Icon, Window, WindowBuilder},
};
use webview2_com::{
    take_pwstr, AddScriptToExecuteOnDocumentCreatedCompletedHandler,
    ContainsFullScreenElementChangedEventHandler,
    Microsoft::Web::WebView2::Win32::ICoreWebView2Settings9, WebMessageReceivedEventHandler,
};
use windows::{
    core::{Interface, BOOL, HSTRING, PWSTR},
    Win32::{
        Foundation::{GetLastError, ERROR_ALREADY_EXISTS, HANDLE, WAIT_OBJECT_0},
        System::Threading::{CreateEventW, CreateMutexW, SetEvent, WaitForSingleObject},
        UI::{
            Shell::ShellExecuteW,
            WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, SW_SHOWNORMAL},
        },
    },
};
use wry::{
    NewWindowResponse, WebContext, WebView, WebViewBuilder, WebViewBuilderExtWindows,
    WebViewExtWindows,
};
type Result<T> = std::result::Result<T, String>;

/// Static dark startup backdrop shown while local data is prepared.
/// No animation, fade or artificial minimum display time.
const LOADING_HTML: &str = r#"<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Local Box</title>
<style>
html,body{height:100%;margin:0;background:#0B0B0C;color:#949498}
body{display:grid;place-items:center;font:14px "Microsoft YaHei UI","Segoe UI",sans-serif}
</style></head><body>正在启动…</body></html>"#;

enum Ui {
    Page(Result<PathBuf>),
    Message(PathBuf, Value),
    Fullscreen(bool),
    Ready(String, bool),
}
enum Work {
    Prepare,
    Ready(String),
    Stop,
}

fn show_error(text: &str) {
    unsafe {
        MessageBoxW(
            None,
            &HSTRING::from(text),
            &HSTRING::from(paths::APP_TITLE),
            MB_ICONERROR,
        );
    }
}
fn external(url: &str) {
    if url.starts_with("https://") || url.starts_with("http://") {
        unsafe {
            ShellExecuteW(
                None,
                windows::core::w!("open"),
                &HSTRING::from(url),
                None,
                None,
                SW_SHOWNORMAL,
            );
        }
    }
}
fn put<const N: usize>(field: &mut [u16; N], text: &str) {
    let units: Vec<u16> = text.encode_utf16().take(N - 1).collect();
    field.fill(0);
    field[..units.len()].copy_from_slice(&units);
}

/// Same balloon the C# host showed; silently ignored when the shell refuses it.
fn notify(window: &Window, text: &str) {
    use windows::Win32::UI::Shell::{
        Shell_NotifyIconW, NIF_INFO, NIF_TIP, NIIF_INFO, NIM_ADD, NIM_MODIFY, NOTIFYICONDATAW,
    };
    let mut data = NOTIFYICONDATAW {
        cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
        hWnd: chrome::hwnd(window),
        uFlags: NIF_INFO | NIF_TIP,
        ..Default::default()
    };
    put(&mut data.szTip, "Local Box");
    put(&mut data.szInfoTitle, "Local Box");
    put(&mut data.szInfo, text);
    data.dwInfoFlags = NIIF_INFO;
    unsafe {
        let _ = Shell_NotifyIconW(NIM_ADD, &data);
        let _ = Shell_NotifyIconW(NIM_MODIFY, &data);
    }
}
// Match the original host's directory-scoped mutex and activation event.
fn instance(root: &Path, smoke: bool) -> Result<Option<HANDLE>> {
    let key = root
        .to_string_lossy()
        .replace('/', "\\")
        .trim_end_matches('\\')
        .to_uppercase();
    let name = format!(
        "Local\\Bridge_{}{}",
        hex::encode_upper(Sha256::digest(key.as_bytes())),
        if smoke { "_Smoke" } else { "" }
    );
    unsafe {
        // Kernel handles intentionally live until the process exits, including shutdown.
        let _mutex = CreateMutexW(None, true, &HSTRING::from(format!("{name}_Mutex")))
            .map_err(|e| e.to_string())?;
        let existing = GetLastError() == ERROR_ALREADY_EXISTS;
        let activate = CreateEventW(
            None,
            false,
            false,
            &HSTRING::from(format!("{name}_Activate")),
        )
        .map_err(|e| e.to_string())?;
        if existing {
            SetEvent(activate).map_err(|e| e.to_string())?;
            return Ok(None);
        }
        Ok(Some(activate))
    }
}
fn webview(
    window: &Window,
    context: &mut WebContext,
    expected_path: Arc<Mutex<PathBuf>>,
    proxy: EventLoopProxy<Ui>,
    smoke: bool,
    debug: Option<u16>,
) -> Result<WebView> {
    let allowed_nav = expected_path.clone();
    let allowed_msg = expected_path;
    let mut builder = WebViewBuilder::new_with_web_context(context)
        .with_html(LOADING_HTML)
        .with_background_color((11, 11, 12, 255))
        .with_devtools(debug.is_some())
        .with_navigation_handler(move |url| {
            let allowed = allowed_nav.lock().unwrap();
            if !allowed.as_os_str().is_empty()
                && paths::local_path_of(&url).is_some_and(|p| paths::same_path(&p, &allowed))
            {
                return true;
            }
            if !smoke {
                external(&url)
            }
            false
        })
        .with_new_window_req_handler(move |url, _| {
            if !smoke {
                external(&url)
            }
            NewWindowResponse::Deny
        });
    if let Some(port) = debug {
        builder = builder.with_additional_browser_args(format!("--remote-debugging-port={port}"));
    }
    let view = builder.build(window).map_err(|e| e.to_string())?;
    let core = view.webview();
    let send = proxy.clone();
    let mut token = 0;
    // Subscribe before navigation. The existing UI posts objects, not IPC strings.
    unsafe {
        let settings = core.Settings().map_err(|e| e.to_string())?;
        if let Ok(s) = settings.cast::<ICoreWebView2Settings9>() {
            let _ = s.SetIsNonClientRegionSupportEnabled(true);
        }
        core.add_WebMessageReceived(
            &WebMessageReceivedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut url = PWSTR::null();
                args.Source(&mut url)?;
                let Some(source) = paths::local_path_of(&take_pwstr(url)) else {
                    return Ok(());
                };
                {
                    let allowed = allowed_msg.lock().unwrap();
                    if allowed.as_os_str().is_empty() || !paths::same_path(&source, &allowed) {
                        return Ok(());
                    }
                }
                let mut json = PWSTR::null();
                args.WebMessageAsJson(&mut json)?;
                let text = take_pwstr(json);
                if text.len() <= 4096 {
                    if let Ok(value) = serde_json::from_str(&text) {
                        let _ = send.send_event(Ui::Message(source, value));
                    }
                }
                Ok(())
            })),
            &mut token,
        )
        .map_err(|e| e.to_string())?;
        core.add_ContainsFullScreenElementChanged(
            &ContainsFullScreenElementChangedEventHandler::create(Box::new(move |web, _| {
                if let Some(web) = web {
                    let mut on = BOOL(0);
                    web.ContainsFullScreenElement(&mut on)?;
                    let _ = proxy.send_event(Ui::Fullscreen(on.as_bool()));
                }
                Ok(())
            })),
            &mut token,
        )
        .map_err(|e| e.to_string())?;
    }
    Ok(view)
}
fn post(view: &WebView, value: Value) {
    unsafe {
        let _ = view
            .webview()
            .PostWebMessageAsJson(&HSTRING::from(value.to_string()));
    }
}

fn run() -> Result<()> {
    let args: Vec<_> = std::env::args().collect();
    let root = paths::resolve_root();
    let smoke = args.iter().any(|a| a == "--smoke-test");
    if smoke && !paths::isolated_marker(&root).is_file() {
        return Err("桌面测试仅允许在隔离目录运行".into());
    }
    let debug = paths::debug_port(&args, smoke)?;
    let Some(activate) = instance(&root, smoke)? else {
        return Ok(());
    };
    let events = EventLoopBuilder::<Ui>::with_user_event().build();
    let proxy = events.create_proxy();
    let window = WindowBuilder::new()
        .with_title(paths::APP_TITLE)
        .with_decorations(false)
        .with_undecorated_shadow(true)
        .with_window_icon(Icon::from_path(root.join("assets/LocalBox.ico"), None).ok())
        .with_inner_size(LogicalSize::new(1200., 760.))
        .with_min_inner_size(LogicalSize::new(760., 520.))
        .with_visible(false)
        .build(&events)
        .map_err(|e| e.to_string())?;
    chrome::prepare(&window);
    let mut context = WebContext::new(Some(root.join(if smoke {
        "desktop/isolated-profile"
    } else {
        "desktop/profile"
    })));
    let expected = Arc::new(Mutex::new(PathBuf::new()));
    let mut view = Some(webview(
        &window,
        &mut context,
        expected.clone(),
        proxy.clone(),
        smoke,
        debug,
    )?);
    window.set_visible(true);
    if let Some(v) = view.as_ref() {
        let _ = v.focus();
    }
    let cancelled = Arc::new(AtomicBool::new(false));
    let (work, queue) = mpsc::channel();
    let send = proxy.clone();
    let cancel = cancelled.clone();
    let mut worker = Some(std::thread::spawn(move || {
        let mut services = services::Services::new(&root);
        let stopping = || cancel.load(Ordering::Acquire);
        while let Ok(job) = queue.recv() {
            if stopping() {
                break;
            }
            match job {
                Work::Prepare => {
                    let path = if smoke {
                        paths::page_for(&root)
                    } else {
                        services.prepare_page(&stopping)
                    };
                    let ok = path.is_ok();
                    let _ = send.send_event(Ui::Page(path));
                    if ok && !smoke {
                        let _ = services.ensure_ready(&stopping);
                    }
                }
                Work::Ready(id) => {
                    let ready = !smoke && services.ensure_ready(&stopping).is_ok();
                    let _ = send.send_event(Ui::Ready(id, ready));
                }
                Work::Stop => break,
            }
        }
    }));
    let _ = work.send(Work::Prepare);
    let mut current = PathBuf::new();
    let start = Instant::now();
    events.run(move |event, _, flow| {
        *flow = ControlFlow::WaitUntil(Instant::now() + Duration::from_millis(250));
        match event {
            Event::UserEvent(Ui::Page(path)) => {
                let result = path.and_then(|p| {
                    let Some(v) = view.as_ref() else {
                        return Err("窗口尚未准备好".into());
                    };
                    if current != p {
                        let script = page::desktop_script(&p, smoke);
                        let core = v.webview().clone();
                        AddScriptToExecuteOnDocumentCreatedCompletedHandler::wait_for_async_operation(
                            Box::new(move |handler| unsafe {
                                core.AddScriptToExecuteOnDocumentCreated(
                                    &HSTRING::from(script),
                                    &handler,
                                )
                                .map_err(webview2_com::Error::WindowsError)
                            }),
                            Box::new(|error_code, _| error_code),
                        )
                        .map_err(|e| e.to_string())?;
                    }
                    *expected.lock().unwrap() = p.clone();
                    v.load_url(&paths::file_url(&p))
                        .map_err(|e| e.to_string())?;
                    current = p;
                    Ok(())
                });
                if let Err(e) = result {
                    if !smoke {
                        show_error(&e)
                    }
                    *flow = ControlFlow::ExitWithCode(1);
                }
            }
            Event::UserEvent(Ui::Message(source, msg)) if source == current => {
                let Some(v) = view.as_ref() else { return };
                if let Some(action) = msg["bridgeWindow"]
                    .as_str()
                    .filter(|a| page::is_window_action(a))
                {
                    match action {
                        "close" => *flow = ControlFlow::Exit,
                        "minimize" if window.fullscreen().is_none() => window.set_minimized(true),
                        "maximize" if window.fullscreen().is_none() => {
                            window.set_maximized(!window.is_maximized())
                        }
                        _ => {}
                    }
                } else if let Some(text) = msg["bridgeNotification"]
                    .as_str()
                    .filter(|t| !t.is_empty() && t.chars().count() <= page::MAX_NOTIFICATION)
                {
                    if !smoke {
                        notify(&window, text);
                    }
                } else if let Some(id) = msg["bridgeServices"].as_str().filter(|s| s.len() < 100) {
                    let _ = work.send(Work::Ready(id.to_owned()));
                } else if !smoke && msg["bridgeAccounts"] == "reload" {
                    let _ = work.send(Work::Prepare);
                } else if let Some(cmd) = msg["bridgeCommand"]
                    .as_str()
                    .filter(|s| !smoke && page::is_command(s))
                {
                    let action = match cmd {
                        "tiktokbridge:play" => "ensure",
                        "tiktokbridge:rebuild" => "rebuild",
                        _ => "sync",
                    };
                    let _ = v.evaluate_script(&format!(
                        "bridgeAccountCommand('{action}').catch(e=>console.error(e.message))"
                    ));
                }
            }
            Event::UserEvent(Ui::Ready(id, ok)) => {
                if let Some(v) = &view {
                    post(v, json!({"bridgeServices":id,"ok":ok}))
                }
            }
            Event::UserEvent(Ui::Fullscreen(on)) => window
                .set_fullscreen(on.then_some(Fullscreen::Borderless(window.current_monitor()))),
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => *flow = ControlFlow::Exit,
            Event::WindowEvent {
                event: WindowEvent::Resized(_),
                ..
            } => {
                if let Some(v) = &view {
                    post(
                        v,
                        json!({"bridgeWindowState":true,"maximized":window.is_maximized()}),
                    );
                }
            }
            Event::MainEventsCleared => {
                if unsafe { WaitForSingleObject(activate, 0) } == WAIT_OBJECT_0 {
                    window.set_minimized(false);
                    window.set_focus();
                    if let Some(v) = &view {
                        let _ = v.focus();
                    }
                }
                if smoke && start.elapsed() > Duration::from_secs(120) {
                    *flow = ControlFlow::ExitWithCode(1)
                }
            }
            Event::LoopDestroyed => {
                cancelled.store(true, Ordering::Release);
                let _ = work.send(Work::Stop);
                view.take();
                if let Some(thread) = worker.take() {
                    let _ = thread.join();
                }
            }
            _ => {}
        }
    });
}
fn main() {
    if let Err(e) = run() {
        if !std::env::args().any(|a| a == "--smoke-test") {
            show_error(&e)
        }
        std::process::exit(1)
    }
}
