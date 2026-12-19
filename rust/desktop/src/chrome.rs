//! Win32 window helpers for the native host: handle lookup and the
//! undecorated-but-resizable frame (port of the C# `WndProc`/`OnHandleCreated`).

use tao::platform::windows::WindowExtWindows;
use tao::window::Window;
use windows::Win32::Foundation::HWND;
use windows::Win32::Graphics::Dwm::{DwmSetWindowAttribute, DWMWA_USE_IMMERSIVE_DARK_MODE};
use windows::Win32::UI::WindowsAndMessaging::{
    GetWindowLongPtrW, SetWindowLongPtrW, SetWindowPos, GWL_STYLE, SWP_FRAMECHANGED,
    SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, WS_THICKFRAME,
};

/// The window's raw handle as a Win32 `HWND`.
pub fn hwnd(window: &Window) -> HWND {
    HWND(window.hwnd() as *mut std::ffi::c_void)
}

/// Re-add `WS_THICKFRAME` so an undecorated window still resizes from its edges,
/// and turn on the DWM dark frame so the border matches the page.
pub fn prepare(window: &Window) {
    let hwnd = hwnd(window);
    if hwnd.0.is_null() {
        return;
    }
    unsafe {
        let style = GetWindowLongPtrW(hwnd, GWL_STYLE);
        let thick = WS_THICKFRAME.0 as isize;
        if style & thick == 0 {
            SetWindowLongPtrW(hwnd, GWL_STYLE, style | thick);
        }
        // Do not set WS_CAPTION: the frontend draws the whole top bar.
        let dark: i32 = 1;
        let _ = DwmSetWindowAttribute(
            hwnd,
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            &dark as *const _ as *const std::ffi::c_void,
            std::mem::size_of::<i32>() as u32,
        );
        let _ = SetWindowPos(
            hwnd,
            None,
            0,
            0,
            0,
            0,
            SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        );
    }
}
