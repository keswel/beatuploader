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
use std::sync::{Arc, Condvar, Mutex, OnceLock};
use std::time::{Duration, Instant};

use tauri::{AppHandle, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use windows_sys::Win32::Foundation::{HWND, RECT};
use windows_sys::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows_sys::Win32::Graphics::Gdi::{CreateRoundRectRgn, SetWindowRgn};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    FindWindowW, GetAncestor, GetForegroundWindow, GetWindowLongPtrW, GetWindowThreadProcessId,
    IsIconic, IsWindowVisible, SetForegroundWindow, SetWindowLongPtrW, SetWindowPos, ShowWindow,
    GA_ROOTOWNER,
    GWL_EXSTYLE, HWND_TOPMOST, SWP_NOACTIVATE, SWP_SHOWWINDOW, SW_HIDE, WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
};
use windows_sys::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
use windows_sys::Win32::UI::Accessibility::{SetWinEventHook, HWINEVENTHOOK};
use windows_sys::Win32::UI::Shell::{DefSubclassProc, SetWindowSubclass};
use windows_sys::Win32::UI::WindowsAndMessaging::{WM_NCACTIVATE, WM_NCPAINT};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    GetMessageW, EVENT_SYSTEM_FOREGROUND, MSG, WINEVENT_OUTOFCONTEXT,
};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    GWL_STYLE, SWP_FRAMECHANGED, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, WS_CAPTION,
    WS_MAXIMIZEBOX, WS_MINIMIZEBOX, WS_POPUP, WS_SYSMENU, WS_THICKFRAME,
};

const LABEL: &str = "companion";
/// FL Studio's main window class. The backend's render finds FL by its
/// process; this finds the one window to pin to.
const FL_MAIN_CLASS: &str = "TFruityLoopsMainForm";
/// Gap between the bubble and FL's bottom-right corner, in logical pixels.
const MARGIN: f64 = 16.0;
/// How often the bubble follows FL and its own mode while something moves:
/// once a frame, so the clip and position keep up. Otherwise it checks less
/// often (FL sessions can be heavy, so it stays out of the way), and a mode
/// change from the sidecar wakes it at once.
const FRAME: Duration = Duration::from_millis(16);
const SHOWN_PAUSE: Duration = Duration::from_millis(100);
/// Hidden, it only needs to notice FL coming to the front, which
/// `watch_foreground` reports at once; this is the fallback.
const HIDDEN_PAUSE: Duration = Duration::from_millis(1000);
/// How long after FL's window last moved it's still followed every frame.
const MOVING: Duration = Duration::from_millis(500);

static WAKE: Condvar = Condvar::new();
static WOKEN: Mutex<bool> = Mutex::new(false);

/// Wake the follow loop now (the sidecar reported a change).
fn wake() {
    *WOKEN.lock().unwrap() = true;
    WAKE.notify_all();
}

/// Wake the follow loop whenever another window comes to the front, so the
/// bubble appears as soon as FL does, however slowly it's polling. The hook's
/// callbacks arrive on the thread that set it, through its message loop.
fn watch_foreground() {
    std::thread::spawn(|| unsafe {
        unsafe extern "system" fn on_foreground(
            _hook: HWINEVENTHOOK,
            _event: u32,
            _hwnd: HWND,
            _object: i32,
            _child: i32,
            _thread: u32,
            _time: u32,
        ) {
            wake();
        }
        let hook = SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_SYSTEM_FOREGROUND,
            std::ptr::null_mut(),
            Some(on_foreground),
            0,
            0,
            WINEVENT_OUTOFCONTEXT,
        );
        if hook.is_null() {
            log::warn!("companion: no foreground hook; falling back to polling");
            return;
        }
        let mut msg: MSG = std::mem::zeroed();
        while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {}
    });
}

/// How long to pause while the bubble is shown: a frame while the clip is
/// changing or FL's window moved recently, otherwise `SHOWN_PAUSE`.
fn shown_pace(clip_changing: bool, since_fl_moved: Duration) -> Duration {
    if clip_changing || since_fl_moved < MOVING {
        FRAME
    } else {
        SHOWN_PAUSE
    }
}

/// Sleep for `pause`, or until `wake` is called.
fn sleep_or_wake(pause: Duration) {
    let mut woken = WOKEN.lock().unwrap();
    if !*woken {
        woken = WAKE.wait_timeout(woken, pause).unwrap().0;
    }
    *woken = false;
}

/// How long a shrinking clip waits: the page's collapse animation (a spring
/// that settles in about 250 ms) must finish first.
const SHRINK_DELAY: Duration = Duration::from_millis(300);
/// The panel's corner diameter in logical pixels (its 14 px radius, doubled,
/// plus the shadow inset).
const PANEL_CORNER: f64 = 40.0;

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

    /// The visible size in logical pixels, with room for the shadow: what the
    /// window is clipped to. The window itself is always the panel's size.
    fn size(self) -> (f64, f64) {
        match self {
            Mode::Collapsed => (56.0, 56.0),
            Mode::Hover => (300.0, 56.0),
            Mode::Expanded => (380.0, 620.0),
        }
    }

    fn rank(self) -> u8 {
        match self {
            Mode::Collapsed => 0,
            Mode::Hover => 1,
            Mode::Expanded => 2,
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
    clip: Mode,
    scale_milli: i32,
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
                    drop(s);
                    wake();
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

/// The shape the window is clipped to. It follows the mode at once when the
/// bubble grows (so the page's animation isn't cut off), and only after
/// `SHRINK_DELAY` when it shrinks (so the collapse animation can finish).
fn next_clip(clip: Mode, mode: Mode, shrinking_since: Option<Instant>, now: Instant) -> (Mode, Option<Instant>) {
    if mode == clip {
        return (clip, None);
    }
    if mode.rank() > clip.rank() {
        return (mode, None);
    }
    match shrinking_since {
        Some(since) if now.duration_since(since) >= SHRINK_DELAY => (mode, None),
        Some(since) => (clip, Some(since)),
        None => (clip, Some(now)),
    }
}

/// `clip`'s rectangle in a window of `w`×`h` physical pixels: the bottom-right
/// corner, where the page draws the bubble, pill or panel. Returns
/// (left, top, right, bottom, corner diameter).
fn clip_rect(w: i32, h: i32, clip: Mode, scale: f64) -> (i32, i32, i32, i32, i32) {
    let (lw, lh) = clip.size();
    let (cw, ch) = ((lw * scale).round() as i32, (lh * scale).round() as i32);
    let corner = match clip {
        // Fully round ends, like the pill.
        Mode::Collapsed | Mode::Hover => ch,
        Mode::Expanded => (PANEL_CORNER * scale).round() as i32,
    };
    (w - cw, h - ch, w, h, corner)
}

/// The bubble window's frame messages: activation changes are passed on
/// with `lParam = -1`, which tells Windows not to repaint the frame for them,
/// and frame painting itself is skipped (the window has no visible frame).
unsafe extern "system" fn no_frame_paint(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
    _id: usize,
    _data: usize,
) -> LRESULT {
    match msg {
        WM_NCACTIVATE => DefSubclassProc(hwnd, msg, wparam, -1),
        WM_NCPAINT => 0,
        _ => DefSubclassProc(hwnd, msg, wparam, lparam),
    }
}

/// `style` with every frame and caption style replaced by `WS_POPUP`.
fn popup_style(style: u32) -> u32 {
    (style & !(WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)) | WS_POPUP
}

/// Every tick: show the window pinned to FL while FL or the window itself is
/// in front, hide it otherwise.
///
/// The window never changes size: it's always panel-sized, anchored to FL's
/// bottom-right corner, and clipped (a window region) to what the page shows,
/// so clicks around the bubble go to FL. Resizing it instead made each change
/// jump: the window moves at once, the web view redraws a moment later.
fn follow_fl(window: WebviewWindow, hwnd: HWND, port: u16, session: &str, state: &Mutex<State>) {
    let class: Vec<u16> = FL_MAIN_CLASS.encode_utf16().chain(Some(0)).collect();
    let mut applied: Option<Placement> = None;
    let mut was_ours = false;
    let mut clip = Mode::Collapsed;
    let mut shrinking_since: Option<Instant> = None;
    // A plain popup, without the caption styles an undecorated Tauri window
    // keeps: a window with a region gets its frame painted by Windows itself
    // when it's activated (opening the panel), which showed a title bar.
    unsafe {
        let style = GetWindowLongPtrW(hwnd, GWL_STYLE) as u32;
        SetWindowLongPtrW(hwnd, GWL_STYLE, (popup_style(style)) as isize);
        SetWindowPos(
            hwnd,
            std::ptr::null_mut(),
            0,
            0,
            0,
            0,
            SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        );
    }
    // Even as a popup, activating it (clicking the panel) had Windows paint a
    // title bar into it, which then showed through the page's transparent
    // edges until the next full redraw. Hook its messages so the frame is
    // never painted. Subclassing has to happen on the window's own thread.
    let bits = hwnd as isize;
    if let Err(e) = window.run_on_main_thread(move || unsafe {
        SetWindowSubclass(bits as HWND, Some(no_frame_paint), 1, 0);
    }) {
        log::warn!("companion: couldn't hook frame painting: {e}");
    }
    // Fast only while something moves (the clip changing, FL being dragged);
    // a mode change from the sidecar, or another window coming to the front,
    // wakes the loop at once.
    watch_foreground();
    let mut pause = HIDDEN_PAUSE;
    let mut last_frame: Option<(i32, i32, i32, i32)> = None;
    let mut moved_at = Instant::now();
    let mut scale = 1.0;
    loop {
        sleep_or_wake(pause);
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
            // Shown again, it starts from what the page shows then.
            clip = s.mode;
            shrinking_since = None;
            last_frame = None;
            pause = HIDDEN_PAUSE;
            continue;
        }

        let Some(frame) = frame(fl) else { continue };
        let now = Instant::now();
        (clip, shrinking_since) = next_clip(clip, s.mode, shrinking_since, now);
        let bounds = (frame.left, frame.top, frame.right, frame.bottom);
        if last_frame != Some(bounds) {
            // Asked only when FL moves: it's a round trip to the main thread.
            scale = window.scale_factor().unwrap_or(1.0);
            last_frame = Some(bounds);
            moved_at = now;
        }
        pause = shown_pace(shrinking_since.is_some(), now.duration_since(moved_at));
        let (lw, lh) = Mode::Expanded.size();
        let (w, h) = ((lw * scale).round() as i32, (lh * scale).round() as i32);
        let margin = (MARGIN * scale).round() as i32;
        let place = Placement {
            x: frame.right - margin - w,
            // The page draws from the bottom, so the bubble stays in FL's
            // corner even when FL is shorter than the panel.
            y: frame.bottom - margin - h,
            w,
            h,
            clip,
            scale_milli: (scale * 1000.0).round() as i32,
            noactivate: s.mode != Mode::Expanded,
        };
        if applied != Some(place) {
            if applied.map(|a| a.noactivate) != Some(place.noactivate) {
                set_exstyle(hwnd, WS_EX_NOACTIVATE, place.noactivate);
            }
            if applied.map(|a| (a.clip, a.w, a.h, a.scale_milli))
                != Some((place.clip, place.w, place.h, place.scale_milli))
            {
                let (l, t, r, b, corner) = clip_rect(w, h, clip, scale);
                unsafe {
                    // The window owns the region from here on.
                    let region = CreateRoundRectRgn(l, t, r + 1, b + 1, corner, corner);
                    SetWindowRgn(hwnd, region, 1);
                }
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
pub(crate) fn request(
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

#[cfg(test)]
mod tests {
    use super::*;

    const T: Duration = Duration::from_millis(1);

    #[test]
    fn the_clip_grows_at_once() {
        let now = Instant::now();
        assert_eq!(next_clip(Mode::Collapsed, Mode::Hover, None, now), (Mode::Hover, None));
        assert_eq!(next_clip(Mode::Hover, Mode::Expanded, None, now), (Mode::Expanded, None));
        assert_eq!(next_clip(Mode::Collapsed, Mode::Expanded, None, now), (Mode::Expanded, None));
    }

    #[test]
    fn the_clip_shrinks_only_after_the_collapse_animation() {
        let start = Instant::now();
        // The mode shrinks: the clip waits.
        let (clip, since) = next_clip(Mode::Expanded, Mode::Collapsed, None, start);
        assert_eq!((clip, since), (Mode::Expanded, Some(start)));
        // Still waiting just before the delay is up.
        let (clip, since) = next_clip(clip, Mode::Collapsed, since, start + SHRINK_DELAY - T);
        assert_eq!(clip, Mode::Expanded);
        // Then it follows.
        let (clip, since) = next_clip(clip, Mode::Collapsed, since, start + SHRINK_DELAY);
        assert_eq!((clip, since), (Mode::Collapsed, None));
    }

    #[test]
    fn growing_again_while_waiting_to_shrink_cancels_the_shrink() {
        let start = Instant::now();
        let (clip, since) = next_clip(Mode::Hover, Mode::Collapsed, None, start);
        assert_eq!(clip, Mode::Hover);
        // The pointer comes back before the pill finished collapsing.
        let (clip, since) = next_clip(clip, Mode::Hover, since, start + T);
        assert_eq!((clip, since), (Mode::Hover, None));
        // A later shrink starts its own wait.
        let later = start + SHRINK_DELAY * 2;
        assert_eq!(next_clip(clip, Mode::Collapsed, since, later), (Mode::Hover, Some(later)));
    }

    #[test]
    fn it_follows_every_frame_only_while_something_moves() {
        assert_eq!(shown_pace(true, Duration::from_secs(10)), FRAME);
        assert_eq!(shown_pace(false, Duration::ZERO), FRAME);
        assert_eq!(shown_pace(false, MOVING - T), FRAME);
        assert_eq!(shown_pace(false, MOVING), SHOWN_PAUSE);
    }

    #[test]
    fn a_wake_cuts_a_pause_short() {
        wake();
        let start = Instant::now();
        sleep_or_wake(Duration::from_secs(5));
        assert!(start.elapsed() < Duration::from_secs(1));
        // The wake is used up: the next pause runs its course.
        let start = Instant::now();
        sleep_or_wake(Duration::from_millis(30));
        assert!(start.elapsed() >= Duration::from_millis(25));
    }

    #[test]
    fn the_bubble_window_has_no_frame_to_paint() {
        // An undecorated Tauri window keeps its caption and frame styles.
        let undecorated = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | 0x1000_0000;
        let style = popup_style(undecorated);
        assert_eq!(style & (WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX), 0);
        assert_eq!(style & WS_POPUP, WS_POPUP);
        assert_eq!(style & 0x1000_0000, 0x1000_0000); // WS_VISIBLE and others kept
    }

    #[test]
    fn the_clip_sits_in_the_windows_bottom_right_corner() {
        // 150% scale: the window is the panel's 380×620, so 570×930.
        let (l, t, r, b, corner) = clip_rect(570, 930, Mode::Collapsed, 1.5);
        assert_eq!((l, t, r, b, corner), (570 - 84, 930 - 84, 570, 930, 84));
        let (l, t, _, _, corner) = clip_rect(570, 930, Mode::Hover, 1.5);
        assert_eq!((l, t, corner), (570 - 450, 930 - 84, 84));
        let (l, t, _, _, corner) = clip_rect(570, 930, Mode::Expanded, 1.5);
        assert_eq!((l, t, corner), (0, 0, 60));
    }
}
