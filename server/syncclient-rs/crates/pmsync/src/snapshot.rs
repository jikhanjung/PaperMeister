//! What a sync sends and what the server answers: the snapshot (collections, items with
//! their files) and the server's list of files it has no bytes for.

use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Collection {
    pub key: String,
    pub name: String,
    /// The parent's key; empty at the top.
    pub parent: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct FileEntry {
    pub key: String,
    pub filename: String,
    /// Not known for a Zotero file that was not read here (its md5 names it).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sha256: Option<String>,
    #[serde(default)]
    pub md5: String,
    /// Not known for a Zotero file that was not read here.
    pub size: Option<u64>,
}

impl FileEntry {
    /// What names the content: the sha256, else the md5, else nothing.
    pub fn content_id(&self) -> Option<&str> {
        self.sha256
            .as_deref()
            .filter(|s| !s.is_empty())
            .or(Some(self.md5.as_str()).filter(|s| !s.is_empty()))
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Item {
    pub key: String,
    pub item_type: String,
    pub title: String,
    pub collections: Vec<String>,
    pub files: Vec<FileEntry>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub trashed: Option<bool>,
    /// Whatever else the source says of the item (Zotero: creators, date, …).
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

impl Item {
    pub fn is_trashed(&self) -> bool {
        self.trashed == Some(true)
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Snapshot {
    pub source_version: String,
    pub collections: Vec<Collection>,
    pub items: Vec<Item>,
}

/// The body of one snapshot request.
#[derive(Serialize)]
pub struct SnapshotRequest<'a> {
    pub source_version: &'a str,
    pub collections: &'a [Collection],
    pub items: &'a [Item],
    pub allow_mass_removal: bool,
    /// A piece of a big snapshot: it adds and changes, and removes nothing it leaves out.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub partial: bool,
    /// With `partial`: every live key of the whole, so the server's guard can judge.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub keys: Option<&'a [String]>,
}

/// A file the server has no bytes for (`missing` in the snapshot and status answers).
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Missing {
    pub item: String,
    pub key: String,
    #[serde(default, deserialize_with = "null_as_empty")]
    pub filename: String,
    #[serde(default, deserialize_with = "null_as_empty")]
    pub md5: String,
    #[serde(default, deserialize_with = "null_as_empty")]
    pub sha256: String,
    #[serde(default)]
    pub size: Option<u64>,
}

impl Missing {
    /// One upload per distinct content: the sha256, else the md5, else the file itself.
    pub fn ident(&self) -> String {
        if !self.sha256.is_empty() {
            self.sha256.clone()
        } else if !self.md5.is_empty() {
            self.md5.clone()
        } else {
            format!("{}/{}", self.item, self.key)
        }
    }

    pub fn display_name(&self) -> &str {
        if self.filename.is_empty() {
            &self.key
        } else {
            &self.filename
        }
    }
}

fn null_as_empty<'de, D: Deserializer<'de>>(d: D) -> Result<String, D::Error> {
    Ok(Option::<String>::deserialize(d)?.unwrap_or_default())
}
