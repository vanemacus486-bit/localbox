//! The page contract shared with the existing frontend.
//!
//! The frontend (`assets/frontend/bridge.js`, `accounts.js`) already talks to a
//! native host through `chrome.webview.postMessage` and expects:
//!
//! * `window.bridgeServicesReady()` — a promise resolved when local services are
//!   up, implemented by an id round-trip over native messages;
//! * `window.bridgeDesktop(uri)` — launch a `tiktokbridge:` command;
//! * `window.bridgeWindow(action)` — `minimize` / `maximize` / `close`;
//! * a native `{bridgeWindowState, maximized}` message for the caption icon.
//!
//! `desktop/BridgeApp.cs` injected that shim with `AddScriptToExecuteOnDocumentCreatedAsync`.
//! This module is the same script, kept in one place so the tests can assert on it.

use crate::paths;

/// Script injected before any page script runs, on the main frame only.
///
/// The URL guard matters: the same injection applies to sub-frames such as remote
/// video iframes, and those must never receive native command access.
pub fn desktop_script(page: &std::path::Path, smoke: bool) -> String {
    let main_uri = js_string(&paths::file_url(page).to_lowercase());
    let read_only = if smoke {
        "window.__bridgeReadOnlySmoke=true;"
    } else {
        ""
    };
    format!(
        r#"{read_only}(function(){{
if(window!==window.top)return;
var here=decodeURI(location.href.split(/[?#]/)[0]).toLowerCase();
var main=decodeURI({main_uri}).toLowerCase();
if(here!==main)return;
var ready;
window.bridgeServicesReady=function(){{
  if(ready)return ready;
  ready=new Promise(function(resolve,reject){{
    var id=Date.now()+'-'+Math.random(),timer=setTimeout(function(){{done(false);}},45000);
    function receive(e){{if(e.data&&e.data.bridgeServices===id)done(e.data.ok);}}
    function done(ok){{
      clearTimeout(timer);
      chrome.webview.removeEventListener('message',receive);
      if(ok)resolve();
      else{{ready=null;reject(new Error('本地服务尚未就绪，请稍后重试。'));}}
    }}
    chrome.webview.addEventListener('message',receive);
    chrome.webview.postMessage({{bridgeServices:id}});
  }});
  return ready;
}};
window.bridgeDesktop=function(uri){{
  if(typeof uri==='string')chrome.webview.postMessage({{bridgeCommand:uri}});
}};
window.bridgeWindow=function(action){{
  if(typeof action==='string')chrome.webview.postMessage({{bridgeWindow:action}});
}};
}})();"#
    )
}

fn js_string(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '<' => out.push_str("\\u003c"),
            other => out.push(other),
        }
    }
    out.push('"');
    out
}

/// Messages the host accepts from the page. Everything else is dropped.
pub const WINDOW_ACTIONS: [&str; 3] = ["minimize", "maximize", "close"];

/// Command messages accepted from the page. No URI suffix, no arguments, no
/// arbitrary executable — the same closed set the C# host enforced.
pub const COMMANDS: [&str; 4] = [
    "tiktokbridge:play",
    "tiktokbridge:update",
    "tiktokbridge:full",
    "tiktokbridge:rebuild",
];

pub fn is_command(value: &str) -> bool {
    let lower = value.to_ascii_lowercase();
    COMMANDS.contains(&lower.as_str())
}

pub fn is_window_action(value: &str) -> bool {
    WINDOW_ACTIONS.contains(&value)
}

/// Cap on the notification text, matching the C# host's 240-character limit.
pub const MAX_NOTIFICATION: usize = 240;

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn script_guards_frame_and_url() {
        let script = desktop_script(Path::new(r"C:\Box\douyin_data\Bridge.html"), false);
        assert!(script.contains("window!==window.top"));
        assert!(script.contains("file:///c:/box/douyin_data/bridge.html"));
        assert!(script.contains("bridgeServicesReady"));
        assert!(script.contains("bridgeDesktop"));
        assert!(script.contains("bridgeWindow"));
        assert!(!script.contains("__bridgeReadOnlySmoke"));
    }

    #[test]
    fn smoke_script_flags_read_only() {
        let script = desktop_script(Path::new(r"C:\Box\douyin_data\Bridge.html"), true);
        assert!(script.starts_with("window.__bridgeReadOnlySmoke=true;"));
    }

    #[test]
    fn command_set_is_closed() {
        assert!(is_command("tiktokbridge:play"));
        assert!(is_command("TikTokBridge:Full"));
        assert!(!is_command("tiktokbridge:play?x=1"));
        assert!(!is_command("tiktokbridge:"));
        assert!(!is_command("cmd.exe"));
    }

    #[test]
    fn window_actions_are_closed() {
        assert!(is_window_action("minimize"));
        assert!(!is_window_action("explode"));
    }
}
