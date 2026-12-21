//! What each source has sent: item key → {file key: [md5, size, file name]}.
//!
//! Written at the end of every sync, from what the server took. The watcher reads it to
//! tell a new PDF from one that was there before, without asking the server or reading a
//! file. An item whose file failed to go up is left out, so it counts as new and goes
//! again. No record: this source has not been synced whole from here yet.
//!
//! Same file names and shape as the Python pmsync 0.5, so the watcher carries on from its
//! records.

use std::collections::HashSet;
use std::path::PathBuf;

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use crate::config::{data_dir, python_json, write_replace};
use crate::snapshot::Item;

pub type Record = Map<String, Value>;

/// `<data>/sent/<sha256("<api base>|<source id>")[:16]>.json`; the API base is
/// `<server>/api/v1` (`client::Server::base`).
pub fn record_path(api_base: &str, source_id: i64) -> PathBuf {
    let digest = hex::encode(Sha256::digest(format!("{api_base}|{source_id}").as_bytes()));
    data_dir()
        .join("sent")
        .join(format!("{}.json", &digest[..16]))
}

pub fn load(api_base: &str, source_id: Option<i64>) -> Option<Record> {
    let id = source_id.filter(|id| *id != 0)?;
    let text = std::fs::read_to_string(record_path(api_base, id)).ok()?;
    serde_json::from_str(&text).ok()
}

/// Record these items as sent: instead of what was recorded (a whole sync), or beside it (`add`).
pub fn remember(
    api_base: &str,
    source_id: i64,
    items: &[Item],
    without: &HashSet<String>,
    add: bool,
) {
    let mut record = if add {
        load(api_base, Some(source_id)).unwrap_or_default()
    } else {
        Record::new()
    };
    for it in items {
        if without.contains(&it.key) || it.is_trashed() {
            continue;
        }
        let files: Record = it
            .files
            .iter()
            .map(|f| (f.key.clone(), json!([f.md5, f.size, f.filename])))
            .collect();
        record.insert(it.key.clone(), Value::Object(files));
    }
    let path = record_path(api_base, source_id);
    let written = path
        .parent()
        .map_or(Ok(()), std::fs::create_dir_all)
        .and_then(|()| python_json(&record))
        .and_then(|bytes| write_replace(&path, &bytes));
    if let Err(e) = written {
        // The sync itself went through.
        eprintln!("could not write {}: {e}", path.display());
    }
}
