//! The FL Studio companion: a small always-on-top window pinned to the
//! bottom-right of FL Studio's main window, shown only while FL (or the
//! companion itself) is the foreground window.
//!
//! It loads `/companion` from the sidecar like the main window loads the app,
//! so it gets no Tauri IPC. What it should look like (collapsed / hover /
//! expanded, or out of the way while a render drives FL) comes from the
//! sidecar: a thread long-polls `GET /api/companion/window` with the session
//! secret. A second thread follows the foreground window and FL's position.
//!
//! The window is shown, moved and sized with Win32 calls that never activate
//! it: Tauri's `show()` would take focus from FL. Except while the panel is
//! open (it has fields to type in), it's also `WS_EX_NOACTIVATE`, so clicking
//! the bubble doesn't take focus either. Opening the panel does take it.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

use tauri::{AppHandle, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use windows_sys::Win32::Foundation::{HWND, RECT};
use windows_sys::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    FindWindowW, GetAncestor, GetForegroundWindow, GetWindowLongPtrW, GetWindowThreadProcessId,
    IsIconic, IsWindowVisible, SetForegroundWindow, SetWindowLongPtrW, SetWindowPos, ShowWindow,
    GA_ROOTOWNER,
    GWL_EXSTYLE, HWND_TOPMOST, SWP_NOACTIVATE, SWP_SHOWWINDOW, SW_HIDE, WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
};

const LABEL: &str = "companion";
/// FL Studio's main window class. The backend's render finds FL by its
/// process; this finds the one window to pin to.
const FL_MAIN_CLASS: &str = "TFruityLoopsMainForm";
/// Gap between the bubble and FL's bottom-right corner, in logical pixels.
const MARGIN: f64 = 16.0;
const TICK: Duration = Duration::from_millis(100);

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Mode {
    Collapsed,
    Hover,
    Expanded,
}

impl Mode {
    fn parse(s: &str) -> Mode {
        match s {
            "hover" => Mode::Hover,
            "expanded" => Mode::Expanded,
            _ => Mode::Collapsed,
        }
    }

    /// Window size in logical pixels; the page draws inside it with room for
    /// its shadow.
    fn size(self) -> (f64, f64) {
        match self {
            Mode::Collapsed => (56.0, 56.0),
            Mode::Hover => (300.0, 56.0),
            Mode::Expanded => (380.0, 620.0),
        }
    }
}

#[derive(Clone, Copy)]
struct State {
    version: i64,
    mode: Mode,
    driving: bool,
    /// From a render's start until the banner has said it's done.
    exporting: bool,
    enabled: bool,
}

/// What was last applied to the window, so a tick only calls Win32 on change.
#[derive(Clone, Copy, PartialEq, Eq)]
struct Placement {
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    noactivate: bool,
}

/// A hidden, borderless, transparent, always-on-top tool window (out of the
/// taskbar and Alt+Tab) that never activates, loading `path` from the sidecar.
fn overlay(app: &AppHandle, label: &str, port: u16, path: &str) -> Option<(WebviewWindow, HWND)> {
    let url = Url::parse(&format!("http://127.0.0.1:{port}{path}")).unwrap();
    let window = match WebviewWindowBuilder::new(app, label, WebviewUrl::External(url))
        .title("Beatuploader")
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .focused(false)
        .visible(false)
        .inner_size(56.0, 56.0)
        .build()
    {
        Ok(w) => w,
        Err(e) => {
            log::error!("{label} window: {e}");
            return None;
        }
    };
    let hwnd = match window.hwnd() {
        Ok(h) => h.0 as HWND,
        Err(e) => {
            log::error!("{label} hwnd: {e}");
            return None;
        }
    };
    set_exstyle(hwnd, WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, true);
    Some((window, hwnd))
}

pub fn start(app: &AppHandle, port: u16, session: String) {
    let Some((window, hwnd)) = overlay(app, LABEL, port, "/companion") else {
        return;
    };

    let state = Arc::new(Mutex::new(State {
        version: -1,
        mode: Mode::Collapsed,
        driving: false,
        exporting: false,
        enabled: true,
    }));
    let _ = SIDECAR.set((port, session.clone()));
    {
        let state = state.clone();
        let session = session.clone();
        let app = app.clone();
        std::thread::spawn(move || poll_sidecar(&app, port, &session, &state));
    }
    // "Exporting <project>…" while a render runs, then "Done!", so a producer
    // whose cursor is taken over knows why. Clicks pass through it to FL.
    if let Some((banner, banner_hwnd)) = overlay(app, BANNER_LABEL, port, "/companion/banner") {
        let _ = banner.set_ignore_cursor_events(true);
        let state = state.clone();
        let bits = banner_hwnd as isize;
        std::thread::spawn(move || follow_banner(banner, bits as HWND, &state));
    }
    let hwnd_bits = hwnd as isize;
    std::thread::spawn(move || follow_fl(window, hwnd_bits as HWND, port, &session, &state));
}

/// The sidecar's port and session, once it's up: the tray's toggle needs them.
static SIDECAR: OnceLock<(u16, String)> = OnceLock::new();

/// The tray's "Show bubble in FL Studio": saved as a pref, like the Settings
/// switch, and the long-poll then shows or hides the bubble (and re-checks
/// the tray item).
pub fn set_enabled(enabled: bool) {
    let Some((port, session)) = SIDECAR.get().cloned() else {
        return;
    };
    std::thread::spawn(move || {
        let body = format!(r#"{{"companion_enabled":{enabled}}}"#);
        if let Err(e) = request(port, &session, "PATCH", "/api/prefs", Some(&body), Duration::from_secs(5)) {
            log::warn!("companion toggle: {e}");
        }
    });
}

/// Long-poll the sidecar for the window's state; on any error wait and retry.
fn poll_sidecar(app: &AppHandle, port: u16, session: &str, state: &Mutex<State>) {
    loop {
        let since = state.lock().unwrap().version;
        let path = format!("/api/companion/window?since={since}&wait=25");
        match request(port, session, "GET", &path, None, Duration::from_secs(35)) {
            Ok(body) => match serde_json::from_str::<serde_json::Value>(&body) {
                Ok(v) => {
                    let mut s = state.lock().unwrap();
                    s.version = v["version"].as_i64().unwrap_or(-1);
                    s.mode = Mode::parse(v["mode"].as_str().unwrap_or(""));
                    s.driving = v["driving"].as_bool().unwrap_or(false);
                    s.exporting = v["export"].is_object();
                    s.enabled = v["enabled"].as_bool().unwrap_or(true);
                    crate::sync_companion_toggle(app, s.enabled);
                }
                Err(e) => {
                    log::warn!("companion state: {e}");
                    std::thread::sleep(Duration::from_secs(1));
                }
            },
            Err(e) => {
                log::warn!("companion poll: {e}");
                std::thread::sleep(Duration::from_secs(1));
            }
        }
    }
}

/// Every tick: show the window pinned to FL while FL or the window itself is
/// in front, hide it otherwise.
fn follow_fl(window: WebviewWindow, hwnd: HWND, port: u16, session: &str, state: &Mutex<State>) {
    let class: Vec<u16> = FL_MAIN_CLASS.encode_utf16().chain(Some(0)).collect();
    let mut applied: Option<Placement> = None;
    let mut was_ours = false;
    loop {
        std::thread::sleep(TICK);
        let s = *state.lock().unwrap();
        let fg = unsafe { GetForegroundWindow() };
        let ours = !fg.is_null() && (fg == hwnd || unsafe { GetAncestor(fg, GA_ROOTOWNER) } == hwnd);
        let fl = unsafe { FindWindowW(class.as_ptr(), std::ptr::null()) };
        let fl_in_front = !fl.is_null() && !fg.is_null() && pid(fg) == pid(fl);

        // Clicking back into FL closes the panel; the page keeps the fields.
        if was_ours && !ours && s.mode == Mode::Expanded {
            let _ = request(
                port,
                session,
                "PUT",
                "/api/companion/window",
                Some(r#"{"mode":"collapsed"}"#),
                Duration::from_secs(5),
            );
        }
        was_ours = ours;

        let show = s.enabled
            && !s.driving
            && !fl.is_null()
            && unsafe { IsWindowVisible(fl) } != 0
            && unsafe { IsIconic(fl) } == 0
            && (fl_in_front || ours);
        if !show {
            if applied.take().is_some() {
                unsafe { ShowWindow(hwnd, SW_HIDE) };
            }
            continue;
        }

        let Some(frame) = frame(fl) else { continue };
        let scale = window.scale_factor().unwrap_or(1.0);
        let (lw, lh) = s.mode.size();
        let (w, h) = ((lw * scale).round() as i32, (lh * scale).round() as i32);
        let margin = (MARGIN * scale).round() as i32;
        let place = Placement {
            x: frame.right - margin - w,
            // A panel taller than FL's window still starts inside it.
            y: (frame.bottom - margin - h).max(frame.top),
            w,
            h,
            noactivate: s.mode != Mode::Expanded,
        };
        if applied != Some(place) {
            if applied.map(|a| a.noactivate) != Some(place.noactivate) {
                set_exstyle(hwnd, WS_EX_NOACTIVATE, place.noactivate);
            }
            unsafe {
                SetWindowPos(
                    hwnd,
                    HWND_TOPMOST,
                    place.x,
                    place.y,
                    place.w,
                    place.h,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
            };
            // The producer just clicked to open the panel: take the keyboard
            // so they can type, and so a click back into FL is noticed.
            if !place.noactivate && applied.map(|a| a.noactivate) != Some(false) {
                unsafe { SetForegroundWindow(hwnd) };
            }
            applied = Some(place);
        }
    }
}

const BANNER_LABEL: &str = "companion-banner";
/// The export banner's size, and its gap from the top of FL's window, in
/// logical pixels.
const BANNER_SIZE: (f64, f64) = (680.0, 64.0);
const BANNER_TOP: f64 = 24.0;
/// The banner only appears and goes (nothing animates with the window), so
/// 10 checks a second are plenty.
const BANNER_TICK: Duration = Duration::from_millis(100);

/// Every tick: show the banner top-centre on FL from a render's start until it
/// has said it's done (top-centre on the main monitor before FL's window is
/// up), hide it otherwise.
/// It sits well above FL's export dialogs, which open centred, so it never
/// covers what the render clicks and reads.
fn follow_banner(banner: WebviewWindow, hwnd: HWND, state: &Mutex<State>) {
    let class: Vec<u16> = FL_MAIN_CLASS.encode_utf16().chain(Some(0)).collect();
    let mut shown: Option<(i32, i32, i32, i32)> = None;
    loop {
        std::thread::sleep(BANNER_TICK);
        if !state.lock().unwrap().exporting {
            if shown.take().is_some() {
                unsafe { ShowWindow(hwnd, SW_HIDE) };
            }
            continue;
        }
        let fl = unsafe { FindWindowW(class.as_ptr(), std::ptr::null()) };
        let area = if !fl.is_null()
            && unsafe { IsWindowVisible(fl) } != 0
            && unsafe { IsIconic(fl) } == 0
        {
            frame(fl)
        } else {
            banner.primary_monitor().ok().flatten().map(|m| RECT {
                left: m.position().x,
                top: m.position().y,
                right: m.position().x + m.size().width as i32,
                bottom: m.position().y + m.size().height as i32,
            })
        };
        let Some(area) = area else { continue };
        let scale = banner.scale_factor().unwrap_or(1.0);
        let (w, h) = (
            (BANNER_SIZE.0 * scale).round() as i32,
            (BANNER_SIZE.1 * scale).round() as i32,
        );
        let place = (
            area.left + (area.right - area.left - w) / 2,
            area.top + (BANNER_TOP * scale).round() as i32,
            w,
            h,
        );
        if shown != Some(place) {
            unsafe {
                SetWindowPos(
                    hwnd,
                    HWND_TOPMOST,
                    place.0,
                    place.1,
                    place.2,
                    place.3,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
            };
            shown = Some(place);
        }
    }
}

fn pid(hwnd: HWND) -> u32 {
    let mut pid = 0u32;
    unsafe { GetWindowThreadProcessId(hwnd, &mut pid) };
    pid
}

/// The window's visible bounds, without the invisible resize border.
fn frame(hwnd: HWND) -> Option<RECT> {
    let mut rect = RECT {
        left: 0,
        top: 0,
        right: 0,
        bottom: 0,
    };
    let ok = unsafe {
        DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS as u32,
            &mut rect as *mut RECT as *mut _,
            std::mem::size_of::<RECT>() as u32,
        )
    };
    (ok == 0).then_some(rect)
}

fn set_exstyle(hwnd: HWND, bits: u32, on: bool) {
    unsafe {
        let style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
        let style = if on {
            style | bits as isize
        } else {
            style & !(bits as isize)
        };
        SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style);
    }
}

/// One HTTP/1.1 request to the sidecar, raw over TcpStream like the shell's
/// health check. Returns the body of a 2xx answer.
fn request(
    port: u16,
    session: &str,
    method: &str,
    path: &str,
    body: Option<&str>,
    timeout: Duration,
) -> Result<String, String> {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).map_err(|e| e.to_string())?;
    stream.set_read_timeout(Some(timeout)).map_err(|e| e.to_string())?;
    let body = body.unwrap_or("");
    let req = format!(
        "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Beatuploader-Session: {session}\r\n\
         Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    stream.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).map_err(|e| e.to_string())?;
    let text = String::from_utf8_lossy(&raw);
    let (head, body) = text.split_once("\r\n\r\n").ok_or("malformed response")?;
    let status = head.split(' ').nth(1).unwrap_or("");
    if !status.starts_with('2') {
        return Err(format!("{method} {path}: HTTP {status}"));
    }
    Ok(body.to_string())
}
