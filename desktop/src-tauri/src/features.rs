//! Feature flags, fixed when the shell is built.
//!
//! `desktop/features.json` (committed) says what a build has; releases use it
//! as committed. `BEATUPLOADER_FEATURES` at build time overrides it for one
//! build, e.g. `companion` (on) or `-companion` (off), comma-separated, and
//! cargo rebuilds when it changes. Built in, not read from a file at runtime,
//! so a feature can't be turned on by editing a file on the user's PC.
//!
//! The shell passes the result to the sidecar as `FEATURES` (JSON), which
//! serves it at `GET /api/features` for the page.

use std::collections::BTreeMap;
use std::sync::OnceLock;

const FILE: &str = include_str!("../../features.json");

/// The flags in `file`, with `overrides` ("name" on, "-name" off) applied.
fn resolve(file: &str, overrides: Option<&str>) -> BTreeMap<String, bool> {
    let mut flags: BTreeMap<String, bool> = match serde_json::from_str(file) {
        Ok(flags) => flags,
        Err(e) => {
            log::error!("features.json: {e}; every feature is off");
            BTreeMap::new()
        }
    };
    for name in overrides.unwrap_or("").split(',').map(str::trim).filter(|n| !n.is_empty()) {
        match name.strip_prefix('-') {
            Some(off) => flags.insert(off.to_string(), false),
            None => flags.insert(name.to_string(), true),
        };
    }
    flags
}

pub fn all() -> &'static BTreeMap<String, bool> {
    static FLAGS: OnceLock<BTreeMap<String, bool>> = OnceLock::new();
    FLAGS.get_or_init(|| resolve(FILE, option_env!("BEATUPLOADER_FEATURES")))
}

pub fn enabled(name: &str) -> bool {
    all().get(name).copied().unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_file_decides_without_overrides() {
        let flags = resolve(r#"{"companion": false, "other": true}"#, None);
        assert_eq!(flags.get("companion"), Some(&false));
        assert_eq!(flags.get("other"), Some(&true));
    }

    #[test]
    fn overrides_turn_features_on_and_off() {
        let flags = resolve(r#"{"companion": false, "other": true}"#, Some("companion, -other,new"));
        assert_eq!(flags.get("companion"), Some(&true));
        assert_eq!(flags.get("other"), Some(&false));
        assert_eq!(flags.get("new"), Some(&true));
    }

    #[test]
    fn a_broken_file_means_everything_off() {
        assert!(resolve("not json", None).is_empty());
    }

    #[test]
    fn releases_ship_without_the_companion() {
        // The committed file, as a release build reads it.
        assert_eq!(resolve(FILE, None).get("companion"), Some(&false));
    }
}
