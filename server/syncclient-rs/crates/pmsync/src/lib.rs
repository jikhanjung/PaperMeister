//! PaperMeister Sync — sends PDF folders and Zotero libraries to a PaperMeister server.
//!
//! The library both programs share. Each sync reads a source into a full snapshot,
//! PUTs it, then uploads only the files the server says it lacks. Same behaviour and
//! the same files on disk as the Python pmsync 0.5 (server/syncclient/pmsync), so the
//! one can take over from the other (devlog 20261221_P01).

pub mod app;
pub mod autostart;
pub mod client;
pub mod config;
pub mod fonts;
pub mod hashcache;
pub mod i18n;
pub mod problems;
pub mod sent;
pub mod snapshot;
pub mod sources;
pub mod sync;
pub mod update;
pub mod watch;

/// Tests that change the process's settings folder or language take turns.
#[cfg(test)]
pub(crate) static TEST_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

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

/// (month, day, hour, minute, second) here, of now or of a moment (seconds since 1970).
fn local_parts(at: Option<i64>) -> Option<(u32, u32, u32, u32, u32)> {
    #[cfg(unix)]
    {
        // SAFETY: localtime_r writes only into the tm it is given.
        unsafe {
            let t: libc::time_t = match at {
                Some(s) => s as libc::time_t,
                None => libc::time(std::ptr::null_mut()),
            };
            let mut tm: libc::tm = std::mem::zeroed();
            if libc::localtime_r(&t, &mut tm).is_null() {
                return None;
            }
            Some((
                tm.tm_mon as u32 + 1,
                tm.tm_mday as u32,
                tm.tm_hour as u32,
                tm.tm_min as u32,
                tm.tm_sec as u32,
            ))
        }
    }
    #[cfg(windows)]
    {
        #[repr(C)]
        #[derive(Default)]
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
            fn FileTimeToSystemTime(ft: *const u64, st: *mut SystemTime) -> i32;
            fn SystemTimeToTzSpecificLocalTime(
                tz: *const std::ffi::c_void,
                utc: *const SystemTime,
                local: *mut SystemTime,
            ) -> i32;
        }
        let mut local = SystemTime::default();
        // SAFETY: each call fills the struct it is given; FILETIME is one 64-bit count.
        unsafe {
            match at {
                None => GetLocalTime(&mut local),
                Some(s) => {
                    let ft = (s + 11_644_473_600) as u64 * 10_000_000;
                    let mut utc = SystemTime::default();
                    if FileTimeToSystemTime(&ft, &mut utc) == 0
                        || SystemTimeToTzSpecificLocalTime(std::ptr::null(), &utc, &mut local) == 0
                    {
                        return None;
                    }
                }
            }
        }
        Some((
            local.month as u32,
            local.day as u32,
            local.hour as u32,
            local.minute as u32,
            local.second as u32,
        ))
    }
    #[cfg(not(any(unix, windows)))]
    {
        let _ = at;
        None
    }
}

/// Now, local time, as `MM-DD HH:MM` (what `watch` and the window's log put before a line).
pub fn local_stamp() -> String {
    local_parts(None).map_or_else(String::new, |(mo, d, h, mi, _)| {
        format!("{mo:02}-{d:02} {h:02}:{mi:02}")
    })
}

/// A moment (seconds since 1970) as `MM-DD HH:MM` here.
pub fn local_stamp_at(at: i64) -> String {
    local_parts(Some(at)).map_or_else(String::new, |(mo, d, h, mi, _)| {
        format!("{mo:02}-{d:02} {h:02}:{mi:02}")
    })
}

/// Now, as `HH:MM:SS`.
pub fn local_clock() -> String {
    local_parts(None).map_or_else(String::new, |(_, _, h, mi, s)| {
        format!("{h:02}:{mi:02}:{s:02}")
    })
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
