//! PaperMeister Sync — sends PDF folders and Zotero libraries to a PaperMeister server.
//!
//! The library both programs share. Each sync reads a source into a full snapshot,
//! PUTs it, then uploads only the files the server says it lacks. Same behaviour and
//! the same files on disk as the Python pmsync 0.5 (server/syncclient/pmsync), so the
//! one can take over from the other (devlog 20261221_P01).

pub mod client;
pub mod config;
pub mod fonts;
pub mod hashcache;
pub mod sent;
pub mod snapshot;
pub mod sources;
pub mod sync;

/// The version both programs report, from the workspace's `Cargo.toml`.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// The snapshot protocol (`X-PMSync-Version`) a full snapshot goes as: every server takes it.
pub const PROTOCOL: u32 = 1;
/// The one a partial snapshot goes as (server 0.23+). An older server answers 426, and
/// the client sends the whole snapshot in one request as before.
pub const PARTIAL_PROTOCOL: u32 = 2;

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
