//! Readers that turn a source into a snapshot. Each returns a [`Scan`].

pub mod directory;
pub mod zotero;

use std::collections::HashMap;
use std::io;
use std::path::PathBuf;

use crate::snapshot::Snapshot;

/// Gets bytes the scan found no local copy of (Zotero's Web API), into a temporary file
/// the sync deletes after uploading: `(item key, file key)` → the file.
pub type Fetch = Box<dyn Fn(&str, &str) -> io::Result<PathBuf> + Send + Sync>;

#[derive(Default)]
pub struct Scan {
    pub snapshot: Snapshot,
    /// (item key, file key) → where the bytes are locally, for the uploads.
    pub local: HashMap<(String, String), PathBuf>,
    pub skipped: Vec<String>,
    /// None: nothing to fetch from.
    pub fetch: Option<Fetch>,
}
