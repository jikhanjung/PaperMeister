//! sha256 + md5 of local files, remembered by (path, size, mtime) so a second sync of an
//! unchanged folder reads nothing. One SQLite file in the data dir, `hashes.sqlite3`.
//!
//! **The same table as the Python pmsync 0.5**, keyed by the same strings: the absolute
//! path as Python's `Path.resolve()` writes it (no `\\?\` prefix on Windows; a mapped
//! drive as its `\\server\share` path) and `st_mtime_ns`. Then an update from 0.5 reads
//! no file again.

use std::fs::File;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};

use md5::Md5;
use rusqlite::{Connection, OptionalExtension, params};
use sha2::{Digest, Sha256};

const CHUNK: usize = 1 << 20;

/// (sha256, md5) of a file, hex, read once.
pub fn hash_file(path: &Path) -> io::Result<(String, String)> {
    let mut f = File::open(path)?;
    let (mut sha, mut md5) = (Sha256::new(), Md5::new());
    let mut buf = vec![0u8; CHUNK];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
        md5.update(&buf[..n]);
    }
    Ok((hex::encode(sha.finalize()), hex::encode(md5.finalize())))
}

/// The file's modification time in nanoseconds since 1970 — Python's `st_mtime_ns`.
pub fn mtime_ns(meta: &std::fs::Metadata) -> i64 {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        // FILETIME: 100 ns ticks since 1601 — what Python converts from.
        (meta.last_write_time() as i64 - 116_444_736_000_000_000) * 100
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        meta.mtime() * 1_000_000_000 + meta.mtime_nsec()
    }
    #[cfg(not(any(windows, unix)))]
    {
        meta.modified()
            .ok()
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map_or(0, |d| d.as_nanos() as i64)
    }
}

/// The cache key: the absolute, resolved path as Python's `str(Path(p).resolve())`.
pub fn path_key(path: &Path) -> String {
    let resolved = std::fs::canonicalize(path)
        .or_else(|_| std::path::absolute(path))
        .unwrap_or_else(|_| path.to_path_buf());
    python_form(resolved)
}

/// Windows: `canonicalize` gives verbatim paths (`\\?\C:\…`, `\\?\UNC\server\share\…`);
/// Python's `realpath` takes the prefix off. Elsewhere the path as it is.
fn python_form(path: PathBuf) -> String {
    let s = path.to_string_lossy().into_owned();
    if cfg!(windows) {
        if let Some(rest) = s.strip_prefix(r"\\?\UNC\") {
            return format!(r"\\{rest}");
        }
        if let Some(rest) = s.strip_prefix(r"\\?\") {
            let b = rest.as_bytes();
            if b.len() >= 2 && b[0].is_ascii_alphabetic() && b[1] == b':' {
                return rest.to_owned();
            }
        }
    }
    s
}

pub struct HashCache {
    db: Mutex<Connection>,
    hits: AtomicU64,
    misses: AtomicU64,
}

/// What `get` found: the hashes and the size the file has now.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Hashed {
    pub sha256: String,
    pub md5: String,
    pub size: u64,
}

impl HashCache {
    pub fn open(db_path: &Path) -> rusqlite::Result<Self> {
        if let Some(parent) = db_path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let db = Connection::open(db_path)?;
        db.execute(
            "CREATE TABLE IF NOT EXISTS hashes (path TEXT PRIMARY KEY, size INTEGER, \
             mtime_ns INTEGER, sha256 TEXT, md5 TEXT)",
            [],
        )?;
        Ok(Self {
            db: Mutex::new(db),
            hits: AtomicU64::new(0),
            misses: AtomicU64::new(0),
        })
    }

    pub fn hits(&self) -> u64 {
        self.hits.load(Ordering::Relaxed)
    }

    pub fn misses(&self) -> u64 {
        self.misses.load(Ordering::Relaxed)
    }

    pub fn get(&self, path: &Path) -> io::Result<Hashed> {
        self.get_with(path, |_, _| {})
    }

    /// The file's hashes, reading it only if it changed. `on_read(path, size)` is told
    /// before a file is read through, for progress.
    pub fn get_with(&self, path: &Path, on_read: impl FnOnce(&Path, u64)) -> io::Result<Hashed> {
        let meta = std::fs::metadata(path)?;
        let (size, mtime) = (meta.len(), mtime_ns(&meta));
        let key = path_key(path);
        let row: Option<(i64, i64, String, String)> = {
            let db = self.db.lock().unwrap_or_else(|e| e.into_inner());
            db.query_row(
                "SELECT size, mtime_ns, sha256, md5 FROM hashes WHERE path = ?1",
                [&key],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .optional()
            .map_err(io::Error::other)?
        };
        if let Some((s, m, sha256, md5)) = row
            && s == size as i64
            && m == mtime
        {
            self.hits.fetch_add(1, Ordering::Relaxed);
            return Ok(Hashed { sha256, md5, size });
        }
        on_read(path, size);
        let (sha256, md5) = hash_file(path)?;
        self.misses.fetch_add(1, Ordering::Relaxed);
        let db = self.db.lock().unwrap_or_else(|e| e.into_inner());
        db.execute(
            "INSERT OR REPLACE INTO hashes VALUES (?1, ?2, ?3, ?4, ?5)",
            params![key, size as i64, mtime, sha256, md5],
        )
        .map_err(io::Error::other)?;
        Ok(Hashed { sha256, md5, size })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_second_look_reads_nothing_and_a_change_reads_again() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("a.pdf");
        std::fs::write(&file, b"%PDF-1.4 one").unwrap();
        let cache = HashCache::open(&dir.path().join("cache").join("hashes.sqlite3")).unwrap();
        let first = cache.get(&file).unwrap();
        assert_eq!(first.sha256, hex::encode(Sha256::digest(b"%PDF-1.4 one")));
        assert_eq!(first.md5, hex::encode(Md5::digest(b"%PDF-1.4 one")));
        assert_eq!(first.size, 12);
        let mut read = 0;
        assert_eq!(cache.get_with(&file, |_, _| read += 1).unwrap(), first);
        assert_eq!((read, cache.hits(), cache.misses()), (0, 1, 1));

        std::fs::write(&file, b"%PDF-1.4 two, longer").unwrap();
        assert_ne!(cache.get(&file).unwrap().sha256, first.sha256);
        assert_eq!(cache.misses(), 2);
    }

    /// The row Python 0.5 wrote is taken as it is: same key, same columns.
    #[test]
    fn a_row_python_wrote_is_a_hit() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("b.pdf");
        std::fs::write(&file, b"%PDF").unwrap();
        let db_path = dir.path().join("hashes.sqlite3");
        let meta = std::fs::metadata(&file).unwrap();
        {
            let db = Connection::open(&db_path).unwrap();
            db.execute_batch(
                "CREATE TABLE hashes (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, sha256 TEXT, md5 TEXT)",
            )
            .unwrap();
            db.execute(
                "INSERT INTO hashes VALUES (?1, ?2, ?3, 'from-python', 'md5-python')",
                params![path_key(&file), 4, mtime_ns(&meta)],
            )
            .unwrap();
        }
        let cache = HashCache::open(&db_path).unwrap();
        assert_eq!(cache.get(&file).unwrap().sha256, "from-python");
    }

    #[test]
    fn the_key_is_absolute_and_resolved() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("c.pdf");
        std::fs::write(&file, b"x").unwrap();
        let key = path_key(&dir.path().join(".").join("c.pdf"));
        assert!(Path::new(&key).is_absolute());
        assert!(!key.contains(r"\\?\") && !key.contains("/./"));
        assert_eq!(key, path_key(&file));
    }
}
