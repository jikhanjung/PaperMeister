//! PaperMeister Sync's own update, for the installed Windows program.
//!
//! The server says which version it offers — the newest installer on its download page — and
//! sends it; the size and sha256 it names must match. Installing is the user's press of a
//! button. The installer runs silently, replaces the program, and starts it again.
//!
//! The check proves the file came over whole, not who made it: version, sum and file all come
//! from the same server over plain http, so this trusts the lab's network as much as
//! downloading the installer from the web page does (the user's choice, 2026-12-16). As in
//! the Python pmsync 0.5 (`pmsync/update.py`).

use std::io::{self, Write};
use std::path::{Path, PathBuf};

use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::client::{self, Server};
use crate::config::data_dir;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Offer {
    pub version: String,
    pub size: u64,
    pub sha256: String,
}

/// The program the installer put here (its uninstaller is beside it) — not the portable zip,
/// which has no place to update.
pub fn supported() -> bool {
    cfg!(windows)
        && std::env::current_exe()
            .ok()
            .and_then(|exe| exe.parent().map(|d| d.join("unins000.exe").is_file()))
            .unwrap_or(false)
}

/// `1.2.3` → [1, 2, 3]; None if it is not numbers and dots.
fn number(version: &str) -> Option<Vec<u64>> {
    version.split('.').map(|p| p.parse().ok()).collect()
}

/// The server's version, if it is newer than `now`.
pub fn look(server: &Server, now: &str) -> Result<Option<Offer>, client::Error> {
    let got = match server.sync_client() {
        Ok(v) => v,
        Err(e) if e.status() == Some(404) => return Ok(None), // a server before 0.30
        Err(e) => return Err(e),
    };
    let version = got.get("version").and_then(Value::as_str).unwrap_or("");
    let (Some(theirs), Some(ours)) = (number(version), number(now)) else {
        return Ok(None);
    };
    if theirs <= ours {
        return Ok(None);
    }
    let size = got.get("size").and_then(Value::as_u64).unwrap_or(0);
    let sha256 = got.get("sha256").and_then(Value::as_str).unwrap_or("");
    Ok(Some(Offer {
        version: version.to_owned(),
        size,
        sha256: sha256.to_lowercase(),
    }))
}

/// The installer, downloaded and checked. `progress(per cent)` as it comes.
pub fn fetch(
    server: &Server,
    offer: &Offer,
    mut progress: impl FnMut(u64),
) -> Result<PathBuf, String> {
    let folder = data_dir().join("updates");
    std::fs::create_dir_all(&folder).map_err(|e| e.to_string())?;
    for old in std::fs::read_dir(&folder)
        .map_err(|e| e.to_string())?
        .flatten()
    {
        let _ = std::fs::remove_file(old.path()); // an earlier update's
    }
    let path = folder.join(format!("PaperMeisterSync_v{}_Setup.exe", offer.version));
    let part = path.with_extension("part");
    let mut file = std::fs::File::create(&part).map_err(|e| e.to_string())?;
    let (mut digest, mut size, mut said) = (Sha256::new(), 0u64, None);
    let got = server.get_installer(&offer.version, |chunk| {
        file.write_all(chunk)?;
        digest.update(chunk);
        size += chunk.len() as u64;
        let percent = size * 100 / offer.size.max(1);
        if said != Some(percent) {
            said = Some(percent);
            progress(percent);
        }
        Ok(size <= offer.size)
    });
    drop(file);
    let whole = got.is_ok() && size == offer.size && hex::encode(digest.finalize()) == offer.sha256;
    if !whole {
        let _ = std::fs::remove_file(&part);
        return Err(match got {
            Err(e) => e.to_string(),
            Ok(()) => "the file is not the one the server named".to_owned(),
        });
    }
    std::fs::rename(&part, &path).map_err(|e| e.to_string())?;
    Ok(path)
}

pub fn install_command(path: &Path, background: bool) -> Vec<String> {
    let relaunch = if background {
        "--background"
    } else {
        "--updated"
    };
    vec![
        path.display().to_string(),
        "/SILENT".into(),
        "/SUPPRESSMSGBOXES".into(),
        "/NORESTART".into(),
        "/CLOSEAPPLICATIONS".into(),
        format!("/relaunch={relaunch}"),
    ]
}

/// Start the installer; the caller ends the program at once, so its files can be replaced.
pub fn install(path: &Path, background: bool) -> io::Result<()> {
    let cmd = install_command(path, background);
    std::process::Command::new(&cmd[0])
        .args(&cmd[1..])
        .spawn()
        .map(|_| ())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions_compare_as_numbers() {
        assert!(number("0.10.0") > number("0.9.0"));
        assert!(number("0.6.0") > number("0.5.4"));
        assert_eq!(number("0.6.0-rc1"), None);
        assert_eq!(number(""), None);
    }

    #[test]
    fn the_installer_runs_silently_and_brings_the_program_back() {
        let cmd = install_command(Path::new("S.exe"), true);
        assert_eq!(
            cmd[1..],
            [
                "/SILENT",
                "/SUPPRESSMSGBOXES",
                "/NORESTART",
                "/CLOSEAPPLICATIONS",
                "/relaunch=--background"
            ]
        );
        assert_eq!(
            install_command(Path::new("S.exe"), false)[5],
            "/relaunch=--updated"
        );
    }
}
