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
pub mod watch;

static VERBOSE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// `-v`: every HTTP request on stderr — method, URL, status (or what went wrong), seconds.
pub fn set_verbose(on: bool) {
    VERBOSE.store(on, std::sync::atomic::Ordering::Relaxed);
}

/// Passes a request's outcome through, and tells it under `-v`. No header is printed (the
/// Zotero key and the user ID travel in headers), only the URL.
pub(crate) fn logged(
    method: &str,
    url: &str,
    started: std::time::Instant,
    outcome: Result<ureq::http::Response<ureq::Body>, ureq::Error>,
) -> Result<ureq::http::Response<ureq::Body>, ureq::Error> {
    if VERBOSE.load(std::sync::atomic::Ordering::Relaxed) {
        let secs = started.elapsed().as_secs_f64();
        match &outcome {
            Ok(resp) => eprintln!("{method} {url} {} {secs:.2} s", resp.status().as_u16()),
            Err(e) => eprintln!("{method} {url} failed after {secs:.2} s: {e}"),
        }
    }
    outcome
}

/// Now, local time, as `MM-DD HH:MM` (what `watch` prints before each line).
pub fn local_stamp() -> String {
    #[cfg(unix)]
    {
        // SAFETY: localtime_r writes only into the tm it is given.
        unsafe {
            let t = libc::time(std::ptr::null_mut());
            let mut tm: libc::tm = std::mem::zeroed();
            if libc::localtime_r(&t, &mut tm).is_null() {
                return String::new();
            }
            format!(
                "{:02}-{:02} {:02}:{:02}",
                tm.tm_mon + 1,
                tm.tm_mday,
                tm.tm_hour,
                tm.tm_min
            )
        }
    }
    #[cfg(windows)]
    {
        #[repr(C)]
        struct SystemTime {
            year: u16,
            month: u16,
            day_of_week: u16,
            day: u16,
            hour: u16,
            minute: u16,
            second: u16,
            ms: u16,
        }
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetLocalTime(t: *mut SystemTime);
        }
        let mut t = SystemTime {
            year: 0,
            month: 0,
            day_of_week: 0,
            day: 0,
            hour: 0,
            minute: 0,
            second: 0,
            ms: 0,
        };
        // SAFETY: GetLocalTime fills the struct it is given.
        unsafe { GetLocalTime(&mut t) };
        format!("{:02}-{:02} {:02}:{:02}", t.month, t.day, t.hour, t.minute)
    }
    #[cfg(not(any(unix, windows)))]
    {
        String::new()
    }
}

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

    #[test]
    fn the_stamp_is_month_day_hour_minute() {
        let s = local_stamp();
        let b = s.as_bytes();
        assert_eq!((s.len(), b[2], b[5], b[8]), (11, b'-', b' ', b':'), "{s}");
    }
}
