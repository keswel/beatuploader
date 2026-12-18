//! `beatuploader --sandbox`: the app against fake BeatStars and YouTube, in a
//! data folder of its own. Nothing is sent anywhere and no real account is
//! read, so agents and tests can run the whole app. What the fakes do is in
//! `backend/app/services/platforms/sandbox.py`.
//!
//!   --sandbox                 on
//!   --sandbox-dir <folder>    the data folder; default: a new one in %TEMP%.
//!                             Reusing a sandbox's folder keeps its data.
//!   --sandbox-fail <modes>    what the fakes do, e.g. beatstars=expired,youtube=slow
//!
//! The sidecar writes `sandbox.json` (URL, session secret) into the folder.
//! A launch that can't start says why on stderr and in `report_failure`'s file,
//! because the release exe has no console to show it on.

use std::path::{Path, PathBuf};
use std::sync::OnceLock;

/// Written by the backend into a folder it made for a sandbox.
const MARKER: &str = ".sandbox";

#[derive(Debug, PartialEq)]
pub struct Sandbox {
    pub dir: PathBuf,
    pub fail: String,
}

static ACTIVE: OnceLock<Option<Sandbox>> = OnceLock::new();

/// The sandbox this launch runs, set once by `init`.
pub fn active() -> Option<&'static Sandbox> {
    ACTIVE.get().and_then(Option::as_ref)
}

/// Read the launch flags. A refused sandbox stops the launch, with why.
pub fn init() -> Result<(), String> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let temp = std::env::temp_dir();
    let real = std::env::var_os("APPDATA").map(|a| PathBuf::from(a).join("Beatuploader"));
    let sandbox = parse(&args, &temp, real.as_deref(), std::process::id())?;
    let _ = ACTIVE.set(sandbox);
    Ok(())
}

fn parse(
    args: &[String],
    temp: &Path,
    real_data: Option<&Path>,
    pid: u32,
) -> Result<Option<Sandbox>, String> {
    let (mut on, mut dir, mut fail) = (false, None, String::new());
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        let (name, inline) = match arg.split_once('=') {
            Some((n, v)) => (n, Some(v.to_string())),
            None => (arg.as_str(), None),
        };
        match name {
            "--sandbox" if inline.is_none() => on = true,
            "--sandbox-dir" | "--sandbox-fail" => {
                let value = inline
                    .or_else(|| it.next().cloned())
                    .filter(|v| !v.starts_with("--"))
                    .ok_or(format!("{name} needs a value."))?;
                if name == "--sandbox-dir" {
                    dir = Some(PathBuf::from(value));
                } else {
                    fail = value;
                }
            }
            _ => {}
        }
    }
    if !on {
        if dir.is_some() || !fail.is_empty() {
            return Err("--sandbox-dir and --sandbox-fail only work with --sandbox.".into());
        }
        return Ok(None);
    }
    let dir = match dir {
        Some(d) => std::path::absolute(d).map_err(|e| format!("Bad --sandbox-dir: {e}"))?,
        None => {
            let secs = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |d| d.as_secs());
            temp.join("Beatuploader-sandbox").join(format!("{secs}-{pid}"))
        }
    };
    check_dir(&dir, real_data)?;
    Ok(Some(Sandbox { dir, fail }))
}

/// Where a launch that can't start leaves its reason, since a release build has
/// no console and an agent may not have redirected its output.
pub fn failure_file() -> PathBuf {
    std::env::temp_dir().join("Beatuploader-sandbox-error.txt")
}

/// Say why the sandbox can't start: stderr, and `failure_file`.
pub fn report_failure(message: &str) {
    eprintln!("Beatuploader sandbox: {message}");
    let _ = std::fs::write(failure_file(), format!("{message}\n"));
}

/// The backend checks this too; refusing here says why before anything starts.
fn check_dir(dir: &Path, real_data: Option<&Path>) -> Result<(), String> {
    if let Some(real) = real_data {
        let (d, r) = (lower(dir), lower(real));
        if d.starts_with(&r) || r.starts_with(&d) {
            return Err(format!(
                "{} is, or holds, the real Beatuploader data folder. Pick another sandbox folder.",
                dir.display()
            ));
        }
    }
    let holds_files = dir.read_dir().is_ok_and(|mut entries| entries.next().is_some());
    if holds_files && !dir.join(MARKER).is_file() {
        return Err(format!(
            "{} already has files in it and isn't a sandbox folder. Pick an empty one.",
            dir.display()
        ));
    }
    Ok(())
}

/// Windows paths ignore case.
fn lower(path: &Path) -> PathBuf {
    PathBuf::from(path.to_string_lossy().to_lowercase())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| s.to_string()).collect()
    }

    fn run(list: &[&str], real: Option<&Path>) -> Result<Option<Sandbox>, String> {
        parse(&args(list), Path::new("C:\\Temp"), real, 42)
    }

    #[test]
    fn without_the_flag_there_is_no_sandbox() {
        assert_eq!(run(&["--hidden"], None), Ok(None));
    }

    #[test]
    fn the_default_folder_is_new_and_under_temp() {
        let sandbox = run(&["--sandbox"], None).unwrap().unwrap();
        assert!(sandbox.dir.starts_with("C:\\Temp\\Beatuploader-sandbox"));
        assert!(sandbox.dir.to_string_lossy().ends_with("-42"));
    }

    #[test]
    fn a_given_folder_and_failures_are_kept() {
        let dir = std::env::temp_dir().join("bu-sandbox-parse-test-folder");
        let given = dir.to_string_lossy().to_string();
        let sandbox = run(
            &["--sandbox", "--sandbox-dir", &given, "--sandbox-fail=beatstars=expired"],
            None,
        )
        .unwrap()
        .unwrap();
        assert_eq!(sandbox.dir, dir);
        assert_eq!(sandbox.fail, "beatstars=expired");
    }

    #[test]
    fn only_the_bare_flag_turns_it_on_and_a_value_is_not_another_flag() {
        assert_eq!(run(&["--sandbox=0"], None), Ok(None));
        assert!(run(&["--sandbox", "--sandbox-dir", "--hidden"], None).is_err());
        assert!(run(&["--sandbox", "--sandbox-fail"], None).is_err());
    }

    #[test]
    fn the_extra_flags_need_the_sandbox() {
        assert!(run(&["--sandbox-fail", "beatstars=slow"], None).is_err());
        assert!(run(&["--sandbox-dir"], None).is_err());
    }

    #[test]
    fn the_real_data_folder_is_refused_with_its_parents_and_children() {
        let real = Path::new("C:\\Users\\p\\AppData\\Roaming\\Beatuploader");
        for bad in [
            "C:\\Users\\p\\AppData\\Roaming\\Beatuploader",
            "c:\\users\\p\\appdata\\roaming\\BEATUPLOADER\\x",
            "C:\\Users\\p\\AppData\\Roaming",
        ] {
            assert!(run(&["--sandbox", "--sandbox-dir", bad], Some(real)).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_folder_with_someone_elses_files_is_refused() {
        let dir = std::env::temp_dir().join(format!("bu-sandbox-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("notes.txt"), "mine").unwrap();
        let given = dir.to_string_lossy().to_string();
        assert!(run(&["--sandbox", "--sandbox-dir", &given], None).is_err());
        std::fs::write(dir.join(MARKER), "").unwrap();
        assert!(run(&["--sandbox", "--sandbox-dir", &given], None).is_ok());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
