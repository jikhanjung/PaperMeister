//! The hash cache the Python pmsync 0.5 filled is read here without a file read again:
//! the keys (Python's `Path.resolve()`) and `st_mtime_ns` must come out the same — on
//! Windows above all, where the path has drive letters, `\\?\` prefixes and mapped drives.
//!
//! Needs a Python: `PMSYNC_PYTHON` (the workflows set it; skipped without it). Python runs
//! the 0.5 module itself, `server/syncclient/pmsync/hashcache.py` (standard library only).

use std::path::Path;
use std::process::Command;

use pmsync::hashcache::HashCache;

#[test]
fn rows_python_wrote_are_hits() {
    let Some(python) = std::env::var_os("PMSYNC_PYTHON") else {
        eprintln!("PMSYNC_PYTHON not set: skipped");
        return;
    };
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().join("papers");
    std::fs::create_dir_all(root.join("Trilobites").join("Cambrian")).unwrap();
    let files = [
        root.join("a.pdf"),
        root.join("Trilobites").join("한글 이름.pdf"),
        root.join("Trilobites")
            .join("Cambrian")
            .join("kim 2020.PDF"),
    ];
    for (i, f) in files.iter().enumerate() {
        std::fs::write(f, format!("%PDF-1.4 {i}")).unwrap();
    }
    let db = dir.path().join("hashes.sqlite3");
    let client = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../syncclient");
    // Python is given the paths as the user would: relative ones, through `..`.
    let script = r#"
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from pmsync.hashcache import HashCache
cache = HashCache(Path(sys.argv[2]))
os.chdir(sys.argv[3])
for rel in sys.argv[4:]:
    cache.get(Path(rel))
assert cache.misses == len(sys.argv) - 4, cache.misses
"#;
    let rels: Vec<String> = files
        .iter()
        .map(|f| {
            let rel = f.strip_prefix(&root).unwrap();
            Path::new("..").join(rel).to_string_lossy().into_owned()
        })
        .collect();
    let status = Command::new(python)
        .arg("-c")
        .arg(script)
        .arg(&client)
        .arg(&db)
        .arg(root.join("Trilobites"))
        .args(&rels)
        .status()
        .unwrap();
    assert!(status.success(), "python failed");

    let cache = HashCache::open(&db).unwrap();
    for f in &files {
        cache.get(f).unwrap();
    }
    assert_eq!(
        (cache.hits(), cache.misses()),
        (3, 0),
        "Python's rows were not found"
    );
}
