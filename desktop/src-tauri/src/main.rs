//! Beatuploader desktop shell.
//!
//! The whole app is the existing FastAPI backend + React UI, run locally:
//!   1. pick a free loopback port + a per-launch session secret
//!   2. spawn the backend sidecar (`backend/beatuploader-backend.exe` from the
//!      bundle; `python -m app.desktop` in debug builds) with them
//!   3. show the bundled splash until /health answers, then point the window
//!      at http://127.0.0.1:<port> — the backend serves the UI there
//!   4. live in the tray (closing the window hides it), check for updates
//!
//! The backend exits on its own when our stdin pipe closes, so it can't
//! outlive the shell even if we crash.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod companion;
mod features;
mod job;
mod sandbox;

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use rand::distributions::{Alphanumeric, DistString};
use tauri::menu::{CheckMenuItem, Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::PageLoadEvent;
use tauri::{AppHandle, Manager, RunEvent, Url, WindowEvent, Wry};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
use tauri_plugin_log::{RotationStrategy, Target, TargetKind};
use tauri_plugin_updater::{Update, UpdaterExt};
use windows_sys::Win32::System::Threading::{CREATE_NO_WINDOW, CREATE_SUSPENDED};

const BACKEND_READY_TIMEOUT: Duration = Duration::from_secs(60);

/// The FL companion (the bubble over FL Studio, its export banner and its tray
/// item): the `companion` feature flag (see features.rs), off in releases for
/// now. The Upload page's own "Render from FL Studio" is unaffected.
fn companion_on() -> bool {
    features::enabled("companion")
}

#[derive(Default)]
struct Backend(Mutex<Option<Sidecar>>);

/// The running sidecar, the Job Object it runs in (`None` if Windows refused
/// one), and where it listens.
struct Sidecar {
    child: Child,
    job: Option<job::Job>,
    port: u16,
    session: String,
}

/// The shell's log file: `shell.log` beside the backend's `backend.log`, in
/// the folder `default_data_dir()` in backend/app/config.py uses, so both are
/// in one place when a producer sends them. It never leaves the PC.
fn log_target() -> TargetKind {
    let file_name = Some("shell".to_string());
    match std::env::var_os("APPDATA") {
        Some(appdata) => TargetKind::Folder {
            path: PathBuf::from(appdata).join("Beatuploader").join("logs"),
            file_name,
        },
        None => TargetKind::LogDir { file_name },
    }
}

fn free_port() -> std::io::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

fn backend_command(app: &AppHandle) -> Result<Command, String> {
    if cfg!(debug_assertions) {
        // `tauri dev`: run the backend straight from the repo's venv.
        let backend_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../backend");
        let mut cmd = Command::new(backend_dir.join(".venv/Scripts/python.exe"));
        cmd.args(["-m", "app.desktop"]).current_dir(&backend_dir);
        return Ok(cmd);
    }
    let exe = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("backend")
        .join("beatuploader-backend.exe");
    if !exe.exists() {
        return Err(format!("Backend not found at {}", exe.display()));
    }
    Ok(Command::new(exe))
}

fn spawn_backend(app: &AppHandle, port: u16, session: &str) -> Result<Sidecar, String> {
    let mut cmd = backend_command(app)?;
    cmd.env("BEATUPLOADER_PORT", port.to_string())
        .env("BEATUPLOADER_SESSION", session)
        // Held open for the child's lifetime; EOF = shell is gone, exit.
        .stdin(Stdio::piped());

    // Google "Desktop app" OAuth client, baked in at build time (see
    // desktop/README.md). For desktop clients Google doesn't treat the
    // secret as confidential. In dev, the backend reads them from the env.
    // Not in the sandbox: its fake platforms need no credentials.
    let sandbox = sandbox::active();
    match sandbox {
        Some(sandbox) => {
            cmd.env("SANDBOX", "1")
                .env("DATA_DIR", &sandbox.dir)
                .env("SANDBOX_FAIL", &sandbox.fail);
        }
        None => {
            if let Some(id) = option_env!("BEATUPLOADER_YOUTUBE_CLIENT_ID") {
                cmd.env("YOUTUBE_CLIENT_ID", id);
            }
            if let Some(secret) = option_env!("BEATUPLOADER_YOUTUBE_CLIENT_SECRET") {
                cmd.env("YOUTUBE_CLIENT_SECRET", secret);
            }
        }
    }
    // The page asks the sidecar which features this build has.
    cmd.env("FEATURES", serde_json::to_string(features::all()).unwrap_or_default());

    // Suspended until it's in its job, so nothing it starts can escape it.
    let mut flags = CREATE_SUSPENDED;
    if !cfg!(debug_assertions) {
        // No console window. The sandbox keeps its output, so a refusal reaches
        // whoever launched it; it also never registers "Start with Windows".
        if sandbox.is_none() {
            // For "Start with Windows" (backend/app/services/autostart.py). Not
            // in dev builds, so they never register themselves.
            if let Ok(exe) = std::env::current_exe() {
                cmd.env("BEATUPLOADER_SHELL_EXE", exe);
            }
            // Backend logs to %APPDATA%\Beatuploader\logs.
            cmd.stdout(Stdio::null()).stderr(Stdio::null());
        }
        flags |= CREATE_NO_WINDOW;
    }
    cmd.creation_flags(flags);
    let mut child = cmd.spawn().map_err(|e| format!("Couldn't start the backend: {e}"))?;
    let job = job::Job::assign(&child)
        .map_err(|e| log::warn!("The backend runs without a job: {e}"))
        .ok();
    if let Err(e) = job::resume(child.id()) {
        let _ = child.kill();
        return Err(format!("Couldn't start the backend: {e}"));
    }
    Ok(Sidecar { child, job, port, session: session.to_string() })
}

/// Poll GET /health until it returns 200. Raw HTTP over TcpStream so we don't
/// pull in an HTTP client crate for one request.
fn wait_until_ready(app: &AppHandle, port: u16) -> Result<(), String> {
    let deadline = Instant::now() + BACKEND_READY_TIMEOUT;
    while Instant::now() < deadline {
        if let Some(sidecar) = app.state::<Backend>().0.lock().unwrap().as_mut() {
            if let Ok(Some(status)) = sidecar.child.try_wait() {
                return Err(format!("The backend exited during startup ({status})."));
            }
        }
        if let Ok(mut stream) = TcpStream::connect(("127.0.0.1", port)) {
            let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
            let req = format!(
                "GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
            );
            let mut buf = [0u8; 16];
            if stream.write_all(req.as_bytes()).is_ok()
                && stream.read(&mut buf).is_ok()
                && buf.starts_with(b"HTTP/1.1 200")
            {
                return Ok(());
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    Err("The backend didn't start within a minute.".into())
}

fn stop_backend(app: &AppHandle) {
    if let Some(mut sidecar) = app.state::<Backend>().0.lock().unwrap().take() {
        // Its whole job: what it started (ffmpeg, an FL Studio it opened)
        // would otherwise keep running and hold files an update replaces.
        if let Some(job) = &sidecar.job {
            job.terminate();
        }
        let _ = sidecar.child.kill();
        let _ = sidecar.child.wait();
    }
}

/// The warning to show before installing stops the sidecar, from what it says
/// is running. `None` if nothing is, or if it can't say (then there's nothing
/// true to warn about).
fn running_work(app: &AppHandle) -> Option<String> {
    let (port, session) = {
        let backend = app.state::<Backend>();
        let guard = backend.0.lock().unwrap();
        let sidecar = guard.as_ref()?;
        (sidecar.port, sidecar.session.clone())
    };
    let timeout = Duration::from_secs(5);
    let body = companion::request(port, &session, "GET", "/api/activity", None, timeout)
        .map_err(|e| log::warn!("activity check: {e}"))
        .ok()?;
    let v: serde_json::Value = serde_json::from_str(&body).ok()?;
    running_warning(
        v["uploads"].as_u64().unwrap_or(0),
        v["rendering"].as_bool().unwrap_or(false),
    )
}

fn running_warning(uploads: u64, rendering: bool) -> Option<String> {
    let what = match (uploads, rendering) {
        (0, false) => return None,
        (0, true) => "An FL Studio render is running. Installing now will stop it.",
        (1, false) => "An upload is running. Installing now will stop it.",
        (_, false) => "Uploads are running. Installing now will stop them.",
        (1, true) => "An upload and an FL Studio render are running. Installing now will stop them.",
        (_, true) => "Uploads and an FL Studio render are running. Installing now will stop them.",
    };
    Some(what.to_string())
}

fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// The startup error, kept until the splash has loaded. WebView2 drops an
/// eval that runs before the page's script has (it keeps no queue), and a
/// spawn can fail within milliseconds of launch.
#[derive(Default)]
struct Splash(Mutex<SplashState>);

#[derive(Default)]
struct SplashState {
    loaded: bool,
    error: Option<String>,
}

fn show_error_js(message: &str) -> String {
    format!(
        "window.showError({})",
        serde_json::Value::from(format!("{message} Restart Beatuploader to try again."))
    )
}

fn show_startup_error(app: &AppHandle, message: &str) {
    log::error!("{message}");
    if sandbox::active().is_some() {
        // Nobody is at the splash to press Restart: end the launch, with why.
        sandbox::report_failure(message);
        app.exit(3);
        return;
    }
    let loaded = {
        let state = app.state::<Splash>();
        let mut splash = state.0.lock().unwrap();
        splash.error = Some(message.to_string());
        splash.loaded
    };
    // Not loaded yet: on_page_load shows it.
    if loaded {
        if let Some(window) = app.get_webview_window("main") {
            let _ = window.eval(&show_error_js(message));
        }
    }
}

/// The splash finished loading: show the startup error if there already is
/// one. Only the bundled splash, never a page the sidecar serves.
fn splash_loaded(webview: &tauri::Webview, url: &Url) {
    if webview.label() != "main" || url.host_str() != Some("tauri.localhost") {
        return;
    }
    let error = {
        let state = webview.state::<Splash>();
        let mut splash = state.0.lock().unwrap();
        splash.loaded = true;
        splash.error.clone()
    };
    if let Some(message) = error {
        let _ = webview.eval(&show_error_js(&message));
    }
}

/// The splash, saying the engine stopped, with a Restart button.
const ENGINE_STOPPED_URL: &str = "http://tauri.localhost/index.html?stopped";

/// After startup nothing else notices the sidecar exiting (a crash, the
/// antivirus), and every page would just fail. Say so on the splash instead.
/// Returns when the shell itself stops or replaces the sidecar.
fn watch_backend(app: AppHandle, pid: u32) {
    loop {
        std::thread::sleep(Duration::from_secs(1));
        let state = app.state::<Backend>();
        let mut backend = state.0.lock().unwrap();
        let Some(sidecar) = backend.as_mut().filter(|s| s.child.id() == pid) else {
            return;
        };
        if let Ok(Some(status)) = sidecar.child.try_wait() {
            // Dropping it closes its Job Object, which ends whatever the
            // sidecar left running (ffmpeg, an FL Studio it opened).
            backend.take();
            drop(backend);
            log::error!("The backend stopped ({status}).");
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.navigate(Url::parse(ENGINE_STOPPED_URL).unwrap());
            }
            return;
        }
    }
}

/// The splash's Restart button, after the engine stopped: a new sidecar on a
/// new port with a new session. Only the bundled splash may ask.
#[tauri::command]
fn restart_backend(app: AppHandle, webview: tauri::Webview) {
    let from_splash = webview
        .url()
        .is_ok_and(|url| url.host_str() == Some("tauri.localhost"));
    if !from_splash || app.state::<Backend>().0.lock().unwrap().is_some() {
        return;
    }
    log::info!("Restarting the backend");
    start_backend(app, false);
}

fn start_backend(app: AppHandle, first_launch: bool) {
    std::thread::spawn(move || {
        let port = match free_port() {
            Ok(p) => p,
            Err(e) => return show_startup_error(&app, &format!("No free local port: {e}.")),
        };
        let session = Alphanumeric.sample_string(&mut rand::thread_rng(), 48);
        let pid = match spawn_backend(&app, port, &session) {
            Ok(sidecar) => {
                let pid = sidecar.child.id();
                *app.state::<Backend>().0.lock().unwrap() = Some(sidecar);
                pid
            }
            Err(e) => return show_startup_error(&app, &e),
        };
        if let Err(e) = wait_until_ready(&app, port) {
            stop_backend(&app);
            return show_startup_error(&app, &e);
        }
        let url = Url::parse(&format!("http://127.0.0.1:{port}/upload")).unwrap();
        if let Some(window) = app.get_webview_window("main") {
            let _ = window.navigate(url);
        }
        // The companion's windows keep the port and session they started
        // with, so after a restart they work again only from the next launch.
        if first_launch && companion_on() {
            companion::start(&app, port, session);
        }
        if first_launch && !cfg!(debug_assertions) {
            tauri::async_runtime::spawn(check_for_updates(app.clone(), false));
        }
        watch_backend(app, pid);
    });
}

async fn check_for_updates(app: AppHandle, user_initiated: bool) {
    // A sandbox must never install over the app it runs from.
    if sandbox::active().is_some() {
        return;
    }
    let result = match app.updater() {
        Ok(updater) => updater.check().await,
        Err(e) => Err(e),
    };
    match result {
        Ok(Some(update)) => {
            let prompt = format!(
                "Beatuploader {} is available (you have {}).\n\nInstall it now? The app will restart.",
                update.version, update.current_version
            );
            let handle = app.clone();
            app.dialog()
                .message(prompt)
                .title("Update available")
                .buttons(MessageDialogButtons::OkCancelCustom(
                    "Install".into(),
                    "Later".into(),
                ))
                .show(move |install| {
                    if install {
                        tauri::async_runtime::spawn(install_update(handle, update));
                    }
                });
        }
        Ok(None) if user_initiated => {
            app.dialog()
                .message("You're on the latest version.")
                .title("No updates")
                .show(|_| {});
        }
        Ok(None) => {}
        Err(e) => {
            log::warn!("update check failed: {e}");
            if user_initiated {
                app.dialog()
                    .message(format!("Couldn't check for updates: {e}"))
                    .kind(MessageDialogKind::Error)
                    .show(|_| {});
            }
        }
    }
}

/// Download first, so a failed download stops nothing. Then ask before
/// stopping an upload or render, and stop the sidecar only right before the
/// installer, which replaces its files.
async fn install_update(app: AppHandle, update: Update) {
    let bytes = match update.download(|_, _| {}, || {}).await {
        Ok(bytes) => bytes,
        Err(e) => {
            log::error!("update download failed: {e}");
            app.dialog()
                .message(
                    "The update couldn't be downloaded, so nothing changed. Check your                      internet connection, then try again from the tray: Check for updates.",
                )
                .kind(MessageDialogKind::Error)
                .blocking_show();
            return;
        }
    };
    if let Some(warning) = running_work(&app) {
        let install = app
            .dialog()
            .message(warning)
            .title("Install the update?")
            .buttons(MessageDialogButtons::OkCancelCustom(
                "Install anyway".into(),
                "Later".into(),
            ))
            .blocking_show();
        if !install {
            return;
        }
    }
    stop_backend(&app);
    // On success this doesn't return: the installer runs and the app exits.
    if let Err(e) = update.install(bytes) {
        log::error!("update failed: {e}");
        app.dialog()
            .message(
                "The update couldn't be installed. Beatuploader will restart on the                  version you had.",
            )
            .kind(MessageDialogKind::Error)
            .blocking_show();
    }
    app.restart();
}

/// The tray's "Show bubble in FL Studio" item, kept in step with the pref.
struct CompanionToggle(CheckMenuItem<Wry>);

/// Called by the companion's long-poll with the saved pref, which Settings
/// can change too.
pub(crate) fn sync_companion_toggle(app: &AppHandle, enabled: bool) {
    if let Some(toggle) = app.try_state::<CompanionToggle>() {
        if toggle.0.is_checked().ok() != Some(enabled) {
            let _ = toggle.0.set_checked(enabled);
        }
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open Beatuploader", true, None::<&str>)?;
    let bubble = CheckMenuItem::with_id(
        app,
        "companion",
        "Show bubble in FL Studio",
        true,
        true,
        None::<&str>,
    )?;
    let update = MenuItem::with_id(app, "update", "Check for updates", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let menu = if companion_on() {
        let menu = Menu::with_items(app, &[&open, &bubble, &update, &quit])?;
        app.manage(CompanionToggle(bubble));
        menu
    } else {
        Menu::with_items(app, &[&open, &update, &quit])?
    };

    TrayIconBuilder::with_id("main")
        .icon(app.default_window_icon().unwrap().clone())
        .tooltip("Beatuploader")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => show_main_window(app),
            // The menu has already flipped the check mark.
            "companion" => {
                if let Some(toggle) = app.try_state::<CompanionToggle>() {
                    companion::set_enabled(toggle.0.is_checked().unwrap_or(true));
                }
            }
            "update" => {
                tauri::async_runtime::spawn(check_for_updates(app.clone(), true));
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

fn main() {
    // Release builds abort on panic, so record why before the default hook runs.
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        log::error!("panic: {info}");
        default_hook(info);
    }));

    if let Err(e) = sandbox::init() {
        sandbox::report_failure(&e);
        std::process::exit(2);
    }
    let sandboxed = sandbox::active().is_some();

    let mut logger = tauri_plugin_log::Builder::new()
        .clear_targets()
        .level(log::LevelFilter::Info)
        .max_file_size(1_000_000)
        .rotation_strategy(RotationStrategy::KeepSome(3));
    // The sandbox's folder isn't made yet, and the real logs stay the
    // producer's: it logs to the console only.
    if !sandboxed {
        logger = logger.target(Target::new(log_target()));
    }
    if cfg!(debug_assertions) || sandboxed {
        logger = logger.target(Target::new(TargetKind::Stdout));
    }

    let mut builder = tauri::Builder::default();
    if !sandboxed {
        // Must be first: a second launch just focuses the running instance. A
        // sandbox is its own instance, beside the real app.
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main_window(app);
        }));
    }
    builder
        .plugin(logger.build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Backend::default())
        .invoke_handler(tauri::generate_handler![restart_backend])
        .manage(Splash::default())
        .on_page_load(|webview, payload| {
            if payload.event() == PageLoadEvent::Finished {
                splash_loaded(webview, payload.url());
            }
        })
        .setup(|app| {
            log::info!("Beatuploader {} starting", app.package_info().version);
            if let (Some(sandbox), Some(window)) = (sandbox::active(), app.get_webview_window("main")) {
                log::info!("Sandbox: fake platforms, data in {}", sandbox.dir.display());
                let _ = window.set_title("Beatuploader (sandbox)");
            }
            build_tray(app.handle())?;
            // Started with Windows: stay in the tray (the window starts hidden).
            if !std::env::args().any(|a| a == "--hidden") {
                show_main_window(app.handle());
            }
            start_backend(app.handle().clone(), true);
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the window keeps Beatuploader running in the tray, so
            // uploads in flight finish (and, later, export-watching keeps going).
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building Beatuploader")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                stop_backend(app);
            }
        });
}

#[cfg(test)]
mod tests {
    use super::running_warning;

    #[test]
    fn the_update_warns_only_about_what_is_running() {
        assert_eq!(running_warning(0, false), None);
        assert_eq!(
            running_warning(1, false).as_deref(),
            Some("An upload is running. Installing now will stop it.")
        );
        assert_eq!(
            running_warning(2, false).as_deref(),
            Some("Uploads are running. Installing now will stop them.")
        );
        assert_eq!(
            running_warning(0, true).as_deref(),
            Some("An FL Studio render is running. Installing now will stop it.")
        );
        assert_eq!(
            running_warning(1, true).as_deref(),
            Some("An upload and an FL Studio render are running. Installing now will stop them.")
        );
    }
}
