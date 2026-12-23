//! The files a source could not send, one by one, and why.
//!
//! Beside `sent` (the same file name under `problems/`), written by every sync and by the
//! watcher, read by the window for its list — and by the watcher, so that a file that is no
//! PDF is told once and not tried again until its item changes, in the next run too.

use std::collections::HashSet;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::config::{data_dir, write_replace};
use crate::sent;
use crate::snapshot::Item;
use crate::sources::zotero::looks_like_pdf;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Problem {
    pub item: String,
    pub key: String,
    /// The file's name.
    pub name: String,
    /// `html`, `empty`, `other` — what it is instead of a PDF; `failed` — `why`;
    /// `absent` — not on this computer.
    pub kind: String,
    #[serde(default)]
    pub why: String,
    /// The item's files as they were (`mark`).
    #[serde(default)]
    pub mark: String,
}

impl Problem {
    /// Sending it again would end the same way until the file changes.
    pub fn stays(&self) -> bool {
        matches!(self.kind.as_str(), "html" | "empty" | "other")
    }
}

/// What the file at `path` is, when it is no PDF: the server's own test (`%PDF-` within the
/// first KiB), made here before a byte goes up.
pub fn not_a_pdf(path: &Path) -> io::Result<Option<&'static str>> {
    let mut head = Vec::with_capacity(1024);
    std::fs::File::open(path)?
        .take(1024)
        .read_to_end(&mut head)?;
    Ok(if head.is_empty() {
        Some("empty")
    } else if looks_like_pdf(&head) {
        None
    } else if head.iter().find(|b| !b.is_ascii_whitespace()) == Some(&b'<') {
        Some("html")
    } else {
        Some("other")
    })
}

/// An item's files by content: another file, or a changed one, makes another mark.
pub fn mark(item: &Item) -> String {
    let mut files: Vec<String> = (item.files.iter())
        .map(|f| {
            let content = if f.md5.is_empty() {
                f.sha256.as_deref().unwrap_or("")
            } else {
                &f.md5
            };
            format!("{}:{content}", f.key)
        })
        .collect();
    files.sort();
    files.join(" ")
}

/// Is `item`, as it is now, known to hold a file that is no PDF?
pub fn known(problems: &[Problem], item: &Item) -> bool {
    let mut of_it = problems
        .iter()
        .filter(|p| p.item == item.key && p.stays())
        .peekable();
    of_it.peek().is_some() && {
        let now = mark(item);
        of_it.any(|p| p.mark == now)
    }
}

fn path(api_base: &str, source_id: i64) -> PathBuf {
    let sent = sent::record_path(api_base, source_id);
    data_dir()
        .join("problems")
        .join(sent.file_name().unwrap_or_default())
}

pub fn load(api_base: &str, source_id: Option<i64>) -> Vec<Problem> {
    let Some(id) = source_id.filter(|id| *id != 0) else {
        return Vec::new();
    };
    std::fs::read(path(api_base, id))
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

fn save(api_base: &str, source_id: i64, problems: &[Problem]) {
    let path = path(api_base, source_id);
    if problems.is_empty() {
        let _ = std::fs::remove_file(path);
        return;
    }
    let written = path
        .parent()
        .map_or(Ok(()), std::fs::create_dir_all)
        .and_then(|()| Ok(serde_json::to_vec(problems)?))
        .and_then(|bytes| write_replace(&path, &bytes));
    if let Err(e) = written {
        eprintln!("could not write {}: {e}", path.display());
    }
}

/// What a whole sync found: all there is.
pub fn replace(api_base: &str, source_id: i64, problems: &[Problem]) {
    save(api_base, source_id, problems);
}

/// What came of these items: instead of what was known of them.
pub fn update(api_base: &str, source_id: i64, items: &HashSet<&str>, found: &[Problem]) {
    let mut all = load(api_base, Some(source_id));
    let before = all.clone();
    all.retain(|p| !items.contains(p.item.as_str()));
    all.extend_from_slice(found);
    if all != before {
        save(api_base, source_id, &all);
    }
}

/// Forget the items that are not there any more.
pub fn keep(api_base: &str, source_id: i64, there: impl Fn(&str) -> bool) {
    let mut all = load(api_base, Some(source_id));
    let n = all.len();
    all.retain(|p| there(&p.item));
    if all.len() != n {
        save(api_base, source_id, &all);
    }
}
