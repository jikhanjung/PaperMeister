//! A folder as a source: every PDF under it is an item (keyed by its path relative to the
//! folder, with `/`), every sub-folder holding PDFs a collection (keyed by its relative
//! path, parent = the folder above). Hidden folders and files are skipped; links to
//! folders are not followed.
//!
//! Moving or renaming a file is, to the server, one item removed and one added — with the
//! same hash, so it ties to the same Document and nothing is redone.

use std::collections::{BTreeMap, BTreeSet};
use std::io;
use std::path::Path;

use super::Scan;
use crate::hashcache::{HashCache, mtime_ns};
use crate::snapshot::{Collection, FileEntry, Item};

/// `on_read(path, size)` hears of each file read through (not found in the cache).
pub fn scan(
    root: &Path,
    cache: &HashCache,
    on_read: &mut dyn FnMut(&Path, u64),
) -> io::Result<Scan> {
    if !root.is_dir() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!("not a folder: {}", root.display()),
        ));
    }
    let mut out = Scan::default();
    let mut folders = BTreeSet::new();
    let mut files = Vec::new();
    walk(root, "", true, &mut files)?;
    for (rel, path) in files {
        match cache.get_with(&path, |p, size| on_read(p, size)) {
            Ok(h) => {
                folders.extend(folders_above(&rel));
                let item = pdf_item(&rel, &h.sha256, &h.md5, h.size);
                out.local.insert((item.key.clone(), item.key.clone()), path);
                out.snapshot.items.push(item);
            }
            Err(e) => out.skipped.push(format!("{rel}: {e}")),
        }
    }
    out.snapshot.collections = folder_collections(&folders);
    Ok(out)
}

/// Python's `os.walk` order: a folder's files (sorted), then each sub-folder (sorted) in turn.
/// A sub-folder that cannot be read is passed over; the top one is an error.
fn walk(
    dir: &Path,
    prefix: &str,
    top: bool,
    out: &mut Vec<(String, std::path::PathBuf)>,
) -> io::Result<()> {
    let entries = match std::fs::read_dir(dir) {
        Ok(it) => it,
        Err(e) if top => return Err(e),
        Err(_) => return Ok(()),
    };
    let (mut dirs, mut files) = (Vec::new(), Vec::new());
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.starts_with('.') {
            continue;
        }
        let Ok(ft) = entry.file_type() else { continue };
        if ft.is_dir() {
            dirs.push(name);
        } else if ft.is_symlink() {
            // A link to a file counts as the file; a link to a folder is not walked into.
            if entry.path().is_file() && is_pdf(&name) {
                files.push(name);
            }
        } else if is_pdf(&name) {
            files.push(name);
        }
    }
    files.sort();
    dirs.sort();
    for name in files {
        out.push((format!("{prefix}{name}"), dir.join(&name)));
    }
    for name in dirs {
        walk(&dir.join(&name), &format!("{prefix}{name}/"), false, out)?;
    }
    Ok(())
}

/// Size and modification time (ns), as `listing` gives them for a file.
pub type Signature = (u64, i64);

/// Every PDF under the folder, as `scan` would take it: relative path → (size, mtime_ns).
/// Reads directory entries only, no file — cheap enough for every minute, on a network
/// drive too. A sub-folder that cannot be read is passed over, as in `scan`.
pub fn listing(root: &Path) -> io::Result<BTreeMap<String, Signature>> {
    if !root.is_dir() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!("not a folder: {}", root.display()),
        ));
    }
    let mut out = BTreeMap::new();
    let mut stack = vec![(root.to_path_buf(), String::new())];
    while let Some((folder, prefix)) = stack.pop() {
        let entries = match std::fs::read_dir(&folder) {
            Ok(it) => it,
            Err(e) if prefix.is_empty() => return Err(e),
            Err(_) => continue,
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if name.starts_with('.') {
                continue;
            }
            let Ok(ft) = entry.file_type() else { continue };
            if ft.is_dir() {
                stack.push((entry.path(), format!("{prefix}{name}/")));
            } else if is_pdf(&name)
                // A link to a file counts as the file (its size and time); gone between: skip.
                && let Ok(meta) = std::fs::metadata(entry.path())
                && meta.is_file()
            {
                out.insert(format!("{prefix}{name}"), (meta.len(), mtime_ns(&meta)));
            }
        }
    }
    Ok(out)
}

fn is_pdf(name: &str) -> bool {
    name.to_lowercase().ends_with(".pdf")
}

fn parent_of(rel: &str) -> &str {
    rel.rsplit_once('/').map_or("", |(parent, _)| parent)
}

fn name_of(rel: &str) -> &str {
    rel.rsplit_once('/').map_or(rel, |(_, name)| name)
}

pub fn folders_above(rel: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut p = parent_of(rel);
    while !p.is_empty() {
        out.push(p.to_owned());
        p = parent_of(p);
    }
    out
}

pub fn pdf_item(rel: &str, sha256: &str, md5: &str, size: u64) -> Item {
    let coll = parent_of(rel);
    Item {
        key: rel.to_owned(),
        item_type: "document".to_owned(),
        title: String::new(),
        collections: if coll.is_empty() {
            vec![]
        } else {
            vec![coll.to_owned()]
        },
        files: vec![FileEntry {
            key: rel.to_owned(),
            filename: name_of(rel).to_owned(),
            sha256: Some(sha256.to_owned()),
            md5: md5.to_owned(),
            size: Some(size),
        }],
        trashed: None,
        extra: Default::default(),
    }
}

pub fn folder_collections(folders: &BTreeSet<String>) -> Vec<Collection> {
    folders
        .iter()
        .map(|f| Collection {
            key: f.clone(),
            name: name_of(f).to_owned(),
            parent: parent_of(f).to_owned(),
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn papers() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        std::fs::create_dir_all(root.join("Trilobites/Cambrian")).unwrap();
        std::fs::create_dir_all(root.join("Brachiopods")).unwrap();
        std::fs::create_dir_all(root.join(".hidden")).unwrap();
        std::fs::write(root.join("Trilobites/Cambrian/kim2020.pdf"), b"%PDF kim").unwrap();
        std::fs::write(root.join("Trilobites/lee2019.pdf"), b"%PDF lee").unwrap();
        std::fs::write(root.join("Brachiopods/park2018.PDF"), b"%PDF park").unwrap();
        std::fs::write(root.join("notes.txt"), b"not a pdf").unwrap();
        std::fs::write(root.join(".hidden/secret.pdf"), b"%PDF hidden").unwrap();
        std::fs::write(root.join(".dot.pdf"), b"%PDF dot").unwrap();
        dir
    }

    #[test]
    fn a_folder_becomes_items_and_collections() {
        let dir = papers();
        let cache = HashCache::open(&dir.path().join(".cache/h.sqlite3")).unwrap();
        let mut read = 0;
        let scan = scan(dir.path(), &cache, &mut |_, _| read += 1).unwrap();
        let keys: Vec<&str> = scan.snapshot.items.iter().map(|i| i.key.as_str()).collect();
        assert_eq!(
            keys,
            [
                "Brachiopods/park2018.PDF",
                "Trilobites/lee2019.pdf",
                "Trilobites/Cambrian/kim2020.pdf"
            ]
        );
        assert_eq!(read, 3);
        let colls: Vec<(&str, &str, &str)> = scan
            .snapshot
            .collections
            .iter()
            .map(|c| (c.key.as_str(), c.name.as_str(), c.parent.as_str()))
            .collect();
        assert_eq!(
            colls,
            [
                ("Brachiopods", "Brachiopods", ""),
                ("Trilobites", "Trilobites", ""),
                ("Trilobites/Cambrian", "Cambrian", "Trilobites")
            ]
        );
        let kim = &scan.snapshot.items[2];
        assert_eq!(kim.collections, ["Trilobites/Cambrian"]);
        assert_eq!(kim.files[0].filename, "kim2020.pdf");
        assert_eq!(kim.files[0].size, Some(8));
        assert_eq!(scan.local.len(), 3);
    }

    /// The JSON of an item is what Python 0.5 sends for it.
    #[test]
    fn an_item_serialises_as_python_writes_it() {
        let item = pdf_item("A/b.pdf", "s", "m", 3);
        let json = serde_json::to_value(&item).unwrap();
        assert_eq!(
            json,
            serde_json::json!({"key": "A/b.pdf", "item_type": "document", "title": "", "collections": ["A"],
                "files": [{"key": "A/b.pdf", "filename": "b.pdf", "sha256": "s", "md5": "m", "size": 3}]})
        );
    }

    #[test]
    fn the_listing_is_what_the_scan_takes_without_reading_a_file() {
        let dir = papers();
        let here = listing(dir.path()).unwrap();
        let keys: Vec<&str> = here.keys().map(String::as_str).collect();
        assert_eq!(
            keys,
            [
                "Brachiopods/park2018.PDF",
                "Trilobites/Cambrian/kim2020.pdf",
                "Trilobites/lee2019.pdf"
            ]
        );
        assert_eq!(here["Trilobites/lee2019.pdf"].0, 8);
        assert!(listing(&dir.path().join("none")).is_err());
    }

    #[test]
    fn not_a_folder_is_an_error() {
        let dir = tempfile::tempdir().unwrap();
        let cache = HashCache::open(&dir.path().join("h.sqlite3")).unwrap();
        assert!(scan(&dir.path().join("none"), &cache, &mut |_, _| {}).is_err());
    }
}
