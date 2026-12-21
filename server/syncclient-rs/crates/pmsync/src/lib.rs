//! PaperMeister Sync — sends PDF folders and Zotero libraries to a PaperMeister server.
//!
//! The library both programs share. R0 holds only the version and the font lookup the
//! window needs; the client, sources, sync and watch come in R1–R3 (devlog P01).

pub mod fonts;

/// The version both programs report, from the workspace's `Cargo.toml`.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// What `pmsync --version` prints. The Windows workflow and an update check compare it
/// with `pmsync <version>`, so its shape must not change.
pub fn version_line() -> String {
    format!("pmsync {VERSION}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn version_line_is_pmsync_and_three_numbers() {
        let line = version_line();
        let rest = line.strip_prefix("pmsync ").expect("starts with 'pmsync '");
        let parts: Vec<&str> = rest.split('.').collect();
        assert_eq!(parts.len(), 3, "{line}");
        assert!(parts.iter().all(|p| p.parse::<u32>().is_ok()), "{line}");
    }
}
