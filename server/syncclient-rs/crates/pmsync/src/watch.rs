//! Watching the sources: a new PDF goes up by itself.
//!
//! Adds only. A PDF (a folder's, or a Zotero item's) not in the record of what was sent
//! (`sent`) is sent with `sync::send_new`, which removes nothing. Files that went away and
//! files whose content changed wait for a sync someone starts: a folder that is half there
//! for a moment must not empty a library, and a PDF saved again with a note in it is, to the
//! server, another document to read from the start.
//!
//! A folder is listed every minute — sizes and times, no file read. Change notifications are
//! not used: network drives lose them. A new file goes once its size and time have stood
//! still for `SETTLE` seconds and it has a PDF's beginning and end, so a copy or a download
//! under way is left alone. What waits for a sync is listed file by file (`Look::changes`),
//! so the person can see what that sync would tell the server. Zotero is asked its library
//! version every ten minutes, and read only when that moved.
//!
//! More than `max_new` new PDFs at once are held until someone says so (`allow`): a wrong
//! folder must not fill the server's queue for days.
//!
//! The same watcher as the Python pmsync 0.5's (`pmsync/watch.py`), case for case; the
//! window and `pmsync watch` both drive one.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::io::{self, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Instant;

use serde::Serialize;
use serde_json::Value;

use crate::client::{self, Server};
use crate::config::SourceConfig;
use crate::hashcache::HashCache;
use crate::problems::{self, Problem};
use crate::sent::{self, Record};
use crate::sources::Scan;
use crate::sources::directory::{self, Signature};
use crate::sources::zotero::{self, ZoteroApi, ZoteroError};
use crate::sync::{self, Progress, Report};

/// Seconds between looks.
pub const FOLDER_EVERY: f64 = 60.0;
pub const ZOTERO_EVERY: f64 = 600.0;
/// A file this long unchanged is whole.
pub const SETTLE: f64 = 90.0;
/// Don't wait longer than this for the others to stand still.
pub const SETTLE_MOST: f64 = 1800.0;
pub const MAX_NEW: usize = 100;
/// The longest wait after the server could not be reached.
pub const RETRY_MOST: f64 = 600.0;
/// A file that would not go up: wait this long, then twice as long, … up to `AGAIN_MOST`.
pub const AGAIN: f64 = 300.0;
pub const AGAIN_MOST: f64 = 6.0 * 3600.0;
const TAIL: u64 = 65536;
const UPLOAD_WORKERS: usize = 3;

/// Something a sync would tell the server and the watcher doesn't. `kind`: gone, moved
/// (the same bytes are at `to` now, already sent) or edited.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize)]
pub struct Change {
    pub kind: &'static str,
    pub name: String,
    pub to: String,
}

impl Change {
    fn new(kind: &'static str, name: &str) -> Self {
        Self {
            kind,
            name: name.to_owned(),
            to: String::new(),
        }
    }
}

/// One look at one source. `kind`:
/// quiet — nothing to do; waiting — new files, not whole yet; sent — `report` says what went;
/// held — more new PDFs than max_new, `new` of them; unsynced — never synced whole from here;
/// away — the server (or Zotero, or the folder) can't be reached, `error`; error — `error`.
#[derive(Debug, Serialize)]
pub struct Look {
    pub source: String,
    pub kind: &'static str,
    /// New PDFs.
    pub new: usize,
    /// What waits for a sync.
    pub changes: Vec<Change>,
    /// Still, but not a whole PDF.
    pub unready: Vec<String>,
    /// Found to be no PDF at this look (told once).
    pub refused: Vec<String>,
    pub report: Option<Report>,
    pub error: String,
}

impl Look {
    fn new(source: &str, kind: &'static str) -> Self {
        Self {
            source: source.to_owned(),
            kind,
            new: 0,
            changes: Vec::new(),
            unready: Vec::new(),
            refused: Vec::new(),
            report: None,
            error: String::new(),
        }
    }
}

#[derive(Default)]
struct State {
    due: f64,
    failures: u32,
    /// rel → (size and time, since).
    still: HashMap<String, (Signature, f64)>,
    waiting_since: Option<f64>,
    zotero_version: Option<i64>,
    /// Someone said yes to more than max_new; until all of it has gone.
    allowed: bool,
    /// As last worked out.
    changes: Vec<Change>,
    /// rel → size and time found unchanged / changed.
    same: HashMap<String, Signature>,
    edited: HashMap<String, Signature>,
    /// item → (failures, not before).
    again: HashMap<String, (u32, f64)>,
}

/// Why a look ended early: `Away` passes by itself (the network, a restarting server),
/// `Error` does not.
enum Trouble {
    Away(String),
    Error(String),
}

impl From<client::Error> for Trouble {
    fn from(e: client::Error) -> Self {
        // 5xx: the server is being restarted or deployed; anything else will not pass by itself.
        match e.status() {
            Some(s) if s < 500 => Trouble::Error(e.to_string()),
            _ => Trouble::Away(e.to_string()),
        }
    }
}

impl From<io::Error> for Trouble {
    fn from(e: io::Error) -> Self {
        let name = match e.kind() {
            io::ErrorKind::NotFound => "FileNotFoundError",
            io::ErrorKind::PermissionDenied => "PermissionError",
            _ => "OSError",
        };
        Trouble::Away(format!("{name}: {e}"))
    }
}

impl From<ZoteroError> for Trouble {
    fn from(e: ZoteroError) -> Self {
        match &e {
            ZoteroError::Transport(_) | ZoteroError::Io(_) => Trouble::Away(e.to_string()),
            ZoteroError::Http { status, .. } if *status >= 500 => Trouble::Away(e.to_string()),
            _ => Trouble::Error(e.to_string()),
        }
    }
}

/// A PDF's header near the start and its %%EOF near the end: not a file still being written.
pub fn looks_whole(path: &Path) -> io::Result<bool> {
    let mut f = std::fs::File::open(path)?;
    let mut head = Vec::with_capacity(1024);
    (&mut f).take(1024).read_to_end(&mut head)?;
    if !head.windows(5).any(|w| w == b"%PDF-") {
        return Ok(false);
    }
    let end = f.seek(SeekFrom::End(0))?;
    f.seek(SeekFrom::Start(end.saturating_sub(TAIL)))?;
    let mut tail = Vec::new();
    f.read_to_end(&mut tail)?;
    Ok(tail.windows(5).any(|w| w == b"%%EOF"))
}

pub type Clock = Box<dyn Fn() -> f64 + Send + Sync>;
pub type ZoteroFactory = Box<dyn Fn(&SourceConfig) -> Arc<dyn ZoteroApi> + Send + Sync>;
pub type Heard<'a> = &'a (dyn Fn(&str, Progress) + Sync);

pub struct Watcher {
    cache_path: PathBuf,
    max_new: usize,
    folder_every: f64,
    clock: Clock,
    zotero_api: Option<ZoteroFactory>,
    states: HashMap<String, State>,
}

impl Watcher {
    pub fn new(cache_path: PathBuf, max_new: usize, folder_every: f64) -> Self {
        let start = Instant::now();
        Self {
            cache_path,
            max_new,
            folder_every,
            clock: Box::new(move || start.elapsed().as_secs_f64()),
            zotero_api: None,
            states: HashMap::new(),
        }
    }

    /// Time from elsewhere (tests).
    pub fn with_clock(mut self, clock: Clock) -> Self {
        self.clock = clock;
        self
    }

    /// Zotero from elsewhere (tests); the Web API otherwise.
    pub fn with_zotero(mut self, api: ZoteroFactory) -> Self {
        self.zotero_api = Some(api);
        self
    }

    fn key(cfg: &SourceConfig) -> String {
        let place = if cfg.path.is_empty() {
            &cfg.library_id
        } else {
            &cfg.path
        };
        format!("{}|{}|{}", cfg.kind, place, cfg.name)
    }

    /// Look at every source at the next tick, whatever its turn (after a sync, or an answer).
    pub fn look_soon(&mut self) {
        for st in self.states.values_mut() {
            st.due = 0.0;
            st.zotero_version = None;
            st.again.clear();
            st.edited.clear();
            st.same.clear();
        }
    }

    /// Yes to a source's held PDFs: they go from the next tick on.
    pub fn allow(&mut self, cfg: &SourceConfig) {
        let st = self.states.entry(Self::key(cfg)).or_default();
        st.allowed = true;
        st.due = 0.0;
        st.zotero_version = None;
    }

    /// Look at the sources whose turn it is. A source's own trouble is in its `Look`.
    /// `heard(source, progress)` hears what `sync::send_new` tells.
    pub fn tick(
        &mut self,
        server: &Server,
        sources: &[SourceConfig],
        heard: Option<Heard<'_>>,
    ) -> Vec<Look> {
        let mut looks = Vec::new();
        for cfg in sources {
            let key = Self::key(cfg);
            let mut st = self.states.remove(&key).unwrap_or_default();
            if (self.clock)() < st.due {
                self.states.insert(key, st);
                continue;
            }
            let mut every = if cfg.kind == "directory" {
                self.folder_every
            } else {
                ZOTERO_EVERY
            };
            let look = match self.look(server, cfg, &mut st, heard) {
                Ok(look) => {
                    st.failures = 0;
                    look
                }
                Err(Trouble::Away(error)) => Look {
                    error,
                    ..Look::new(&cfg.name, "away")
                },
                Err(Trouble::Error(error)) => Look {
                    error,
                    ..Look::new(&cfg.name, "error")
                },
            };
            if matches!(look.kind, "away" | "error") {
                st.failures += 1;
                let backed = every * 2f64.powi(st.failures.saturating_sub(1).min(10) as i32);
                every = every.max(RETRY_MOST.min(backed));
            }
            st.due = (self.clock)() + every;
            self.states.insert(key, st);
            looks.push(look);
        }
        looks
    }

    fn look(
        &self,
        server: &Server,
        cfg: &SourceConfig,
        st: &mut State,
        heard: Option<Heard<'_>>,
    ) -> Result<Look, Trouble> {
        let Some(record) = sent::load(&server.base, cfg.server_id) else {
            return Ok(Look::new(&cfg.name, "unsynced"));
        };
        let cache = HashCache::open(&self.cache_path)
            .map_err(|e| Trouble::Error(format!("the hash cache: {e}")))?;
        let name = cfg.name.clone();
        let tell = move |p: Progress| {
            if let Some(h) = heard {
                h(&name, p);
            }
        };
        if cfg.kind == "directory" {
            self.folder(server, cfg, st, record, &cache, &tell)
        } else {
            self.zotero(server, cfg, st, &record, &cache, &tell)
        }
    }

    fn send(
        &self,
        server: &Server,
        cfg: &SourceConfig,
        st: &mut State,
        cache: &HashCache,
        scan: &Scan,
        tell: sync::Tell<'_>,
    ) -> Result<Report, Trouble> {
        let report = sync::send_new(server, cfg, cache, scan, UPLOAD_WORKERS, tell)?;
        let record = sent::load(&server.base, cfg.server_id).unwrap_or_default();
        let bad = problems::load(&server.base, cfg.server_id);
        for it in &scan.snapshot.items {
            let had = record.get(&it.key).and_then(Value::as_object);
            if it
                .files
                .iter()
                .all(|f| had.is_some_and(|h| h.contains_key(&f.key)))
                || problems::known(&bad, it)
            {
                st.again.remove(&it.key); // gone, or no use trying until it changes
            } else {
                let n = st.again.get(&it.key).map_or(0, |a| a.0) + 1;
                let wait = AGAIN_MOST.min(AGAIN * 2f64.powi((n - 1).min(10) as i32));
                st.again.insert(it.key.clone(), (n, (self.clock)() + wait));
            }
        }
        Ok(report)
    }

    fn not_yet(&self, st: &State, key: &str) -> bool {
        st.again
            .get(key)
            .is_some_and(|(_, after)| (self.clock)() < *after)
    }

    fn folder(
        &self,
        server: &Server,
        cfg: &SourceConfig,
        st: &mut State,
        record: Record,
        cache: &HashCache,
        tell: sync::Tell<'_>,
    ) -> Result<Look, Trouble> {
        let (now, root) = ((self.clock)(), PathBuf::from(&cfg.path));
        let here = directory::listing(&root)?;
        let id = cfg.server_id.unwrap_or_default();
        problems::keep(&server.base, id, |rel| here.contains_key(rel));
        let bad = problems::load(&server.base, cfg.server_id);
        // A file known to be no PDF, and still the same, is not new.
        let refused = |rel: &str| {
            bad.iter().any(|p| p.item == rel && p.stays())
                && cache.get(&root.join(rel)).is_ok_and(|h| {
                    let it = directory::pdf_item(rel, &h.sha256, &h.md5, h.size);
                    problems::known(&bad, &it)
                })
        };
        let new: BTreeMap<&String, &Signature> = here
            .iter()
            .filter(|(rel, _)| !record.contains_key(*rel) && !refused(rel))
            .collect();
        let mut look = Look {
            new: new.len(),
            changes: st.changes.clone(),
            ..Look::new(&cfg.name, "quiet")
        };
        st.still = new
            .iter()
            .map(|(rel, sig)| {
                let kept = st
                    .still
                    .get(*rel)
                    .filter(|(was, _)| was == *sig)
                    .copied()
                    .unwrap_or((**sig, now));
                ((*rel).clone(), kept)
            })
            .collect();
        if new.is_empty() {
            st.waiting_since = None;
            st.allowed = false;
            st.changes = folder_changes(st, &root, &here, &record, cache);
            look.changes = st.changes.clone();
            return Ok(look);
        }
        let since = *st.waiting_since.get_or_insert(now);
        if new.len() > self.max_new && !st.allowed {
            look.kind = "held";
            st.changes = folder_changes(st, &root, &here, &record, cache);
            look.changes = st.changes.clone();
            return Ok(look);
        }
        let mut settled: Vec<&String> = st
            .still
            .iter()
            .filter(|(_, (_, at))| now - at >= SETTLE)
            .map(|(rel, _)| rel)
            .collect();
        // Others still arriving: wait, so a big copy is counted whole and goes in one piece.
        if settled.len() < new.len() && now - since < SETTLE_MOST {
            look.kind = "waiting";
            return Ok(look);
        }
        settled.sort();

        let (mut scan, mut items, mut folders) = (Scan::default(), Vec::new(), BTreeSet::new());
        for rel in settled {
            let path = root.join(rel);
            if self.not_yet(st, rel) {
                look.unready.push(rel.clone());
                continue;
            }
            // Standing still, and no PDF: told once, not waited for. (All zeros: a copy that
            // has only reserved its room.)
            if let Ok(Some(kind)) = problems::not_a_pdf(&path)
                && !only_zeros(&path)
                && let Ok(h) = cache.get(&path)
            {
                let it = directory::pdf_item(rel, &h.sha256, &h.md5, h.size);
                let found = Problem {
                    item: rel.clone(),
                    key: rel.clone(),
                    name: rel.clone(),
                    kind: kind.to_owned(),
                    why: String::new(),
                    mark: problems::mark(&it),
                };
                problems::update(&server.base, id, &HashSet::from([rel.as_str()]), &[found]);
                look.refused.push(rel.clone());
                continue;
            }
            let read = looks_whole(&path).and_then(|whole| {
                if !whole {
                    return Ok(None);
                }
                let h = cache.get(&path)?;
                let after = std::fs::metadata(&path)?;
                Ok(Some((h, (after.len(), crate::hashcache::mtime_ns(&after)))))
            });
            let (h, after) = match read {
                Ok(Some(got)) => got,
                Ok(None) => {
                    look.unready.push(rel.clone());
                    continue;
                }
                // Gone again, or held by the program writing it: next time.
                Err(e) => {
                    look.unready.push(format!("{rel}: {e}"));
                    continue;
                }
            };
            if Some(&&after) != new.get(rel) {
                continue; // written to while it was read
            }
            folders.extend(directory::folders_above(rel));
            items.push(directory::pdf_item(rel, &h.sha256, &h.md5, h.size));
            scan.local.insert((rel.clone(), rel.clone()), path);
        }
        if items.is_empty() {
            look.kind = "waiting";
            st.changes = folder_changes(st, &root, &here, &record, cache);
            look.changes = st.changes.clone();
            return Ok(look);
        }
        look.new = items.len();
        scan.snapshot.collections = directory::folder_collections(&folders);
        scan.snapshot.items = items;
        look.report = Some(self.send(server, cfg, st, cache, &scan, tell)?);
        look.kind = "sent";
        st.waiting_since = None;
        // Now, not before: a moved file reads as gone until its new path has been sent.
        let record = sent::load(&server.base, cfg.server_id).unwrap_or(record);
        st.changes = folder_changes(st, &root, &here, &record, cache);
        look.changes = st.changes.clone();
        Ok(look)
    }

    fn zotero(
        &self,
        server: &Server,
        cfg: &SourceConfig,
        st: &mut State,
        record: &Record,
        cache: &HashCache,
        tell: sync::Tell<'_>,
    ) -> Result<Look, Trouble> {
        let api: Arc<dyn ZoteroApi> = match &self.zotero_api {
            Some(make) => make(cfg),
            None => Arc::new(zotero::WebApi::new(&cfg.library_id, &cfg.api_key)),
        };
        let version = api.version()?;
        if Some(version) == st.zotero_version {
            return Ok(Look {
                changes: st.changes.clone(),
                ..Look::new(&cfg.name, "quiet")
            });
        }
        let mut scan = zotero::scan_with(cfg, cache, api, &mut |_, _| {})?;
        let mut look = Look::new(&cfg.name, "quiet");
        let (mut items, mut unready) = (Vec::new(), 0);
        let live: HashSet<&str> = scan
            .snapshot
            .items
            .iter()
            .filter(|it| !it.is_trashed())
            .map(|it| it.key.as_str())
            .collect();
        let at: HashSet<&str> = scan
            .snapshot
            .items
            .iter()
            .filter(|it| live.contains(it.key.as_str()))
            .flat_map(|it| it.files.iter().map(|f| f.key.as_str()))
            .collect();
        // An item gone from Zotero; its file may be under another now.
        for (key, files) in record {
            if live.contains(key.as_str()) {
                continue;
            }
            for (k, row) in files.as_object().into_iter().flatten() {
                if !at.contains(k.as_str()) {
                    look.changes.push(Change::new("gone", row_name(row, k)));
                }
            }
        }
        let id = cfg.server_id.unwrap_or_default();
        problems::keep(&server.base, id, |key| live.contains(key));
        let bad = problems::load(&server.base, cfg.server_id);
        for it in &scan.snapshot.items {
            if it.is_trashed() || problems::known(&bad, it) {
                continue;
            }
            let files: HashMap<&str, &str> = it
                .files
                .iter()
                .map(|f| (f.key.as_str(), f.md5.as_str()))
                .collect();
            let before = record.get(&it.key).and_then(Value::as_object);
            if let Some(before) = before {
                let off: Vec<Change> = before
                    .iter()
                    .filter_map(|(k, row)| {
                        let was = row.get(0).and_then(Value::as_str).unwrap_or("");
                        let now = files.get(k.as_str()).copied();
                        (now != Some(was) && (!was.is_empty() || now.is_none())).then(|| {
                            let kind = if now.is_some() { "edited" } else { "gone" };
                            Change::new(kind, row_name(row, k))
                        })
                    })
                    .collect();
                if !off.is_empty() {
                    // Sending the item would take the old file away.
                    look.changes.extend(off);
                    continue;
                }
                if files.keys().all(|k| before.contains_key(*k)) {
                    continue;
                }
            }
            // (No md5: in Zotero's list before its file has been uploaded there.)
            let incomplete = it
                .files
                .iter()
                .any(|f| f.sha256.as_deref().unwrap_or("").is_empty() && f.md5.is_empty());
            if self.not_yet(st, &it.key) || incomplete {
                unready += 1;
                let title = if it.title.is_empty() {
                    &it.key
                } else {
                    &it.title
                };
                look.unready.push(title.clone());
                continue;
            }
            look.new += files
                .keys()
                .filter(|k| !before.is_some_and(|b| b.contains_key(**k)))
                .count();
            items.push(it.clone());
        }
        st.changes = look.changes.clone();
        if look.new > self.max_new && !st.allowed {
            look.kind = "held";
            return Ok(look);
        }
        if !items.is_empty() {
            scan.snapshot.items = items;
            let report = self.send(server, cfg, st, cache, &scan, tell)?;
            look.report = Some(report);
            look.kind = "sent";
        } else if unready > 0 {
            look.kind = "waiting";
        }
        let left_over = look
            .report
            .as_ref()
            .is_some_and(|r| !r.failed.is_empty() || !r.not_local.is_empty());
        if unready == 0 && !left_over {
            // Nothing left over: read it again when it moves.
            st.zotero_version = Some(version);
            st.allowed = false;
        }
        Ok(look)
    }
}

/// Nothing in it yet but zeros (its first KiB).
fn only_zeros(path: &Path) -> bool {
    let mut head = Vec::new();
    std::fs::File::open(path)
        .and_then(|f| f.take(1024).read_to_end(&mut head))
        .is_ok_and(|n| n > 0 && head.iter().all(|b| *b == 0))
}

/// A sent file's name: the file name recorded with it, else its key.
fn row_name<'a>(row: &'a Value, key: &'a str) -> &'a str {
    row.get(2)
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .unwrap_or(key)
}

/// What a sync would tell the server of the folder's sent files. A file is read again only
/// when its size or time is not what was found before; what came out is kept, so the next
/// minutes cost nothing.
fn folder_changes(
    st: &mut State,
    root: &Path,
    here: &BTreeMap<String, Signature>,
    record: &Record,
    cache: &HashCache,
) -> Vec<Change> {
    let recorded_md5 = |rel: &str| -> String {
        record
            .get(rel)
            .and_then(|files| files.get(rel))
            .and_then(|row| row.get(0))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned()
    };
    for (rel, sig) in here {
        if !record.contains_key(rel)
            || st.same.get(rel) == Some(sig)
            || st.edited.get(rel) == Some(sig)
        {
            continue;
        }
        let Ok(h) = cache.get(&root.join(rel)) else {
            continue;
        };
        if h.md5 == recorded_md5(rel) {
            st.same.insert(rel.clone(), *sig);
            st.edited.remove(rel);
        } else {
            st.edited.insert(rel.clone(), *sig);
            st.same.remove(rel);
        }
    }
    let mut by_md5: HashMap<String, &str> = HashMap::new();
    for (rel, files) in record {
        if here.contains_key(rel) && files.get(rel).is_some() && !st.edited.contains_key(rel) {
            by_md5.insert(recorded_md5(rel), rel);
        }
    }
    let mut out = Vec::new();
    for rel in record.keys() {
        if !here.contains_key(rel) {
            match by_md5.get(&recorded_md5(rel)) {
                Some(to) => out.push(Change {
                    to: (*to).to_owned(),
                    ..Change::new("moved", rel)
                }),
                None => out.push(Change::new("gone", rel)),
            }
        } else if st.edited.contains_key(rel) {
            out.push(Change::new("edited", rel));
        }
    }
    out.sort_by(|a, b| a.name.cmp(&b.name));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_whole_pdf_has_its_beginning_and_its_end() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("a.pdf");
        std::fs::write(&p, b"%PDF-1.4\n...\n%%EOF\n").unwrap();
        assert!(looks_whole(&p).unwrap());
        std::fs::write(&p, b"%PDF-1.4\n... half").unwrap();
        assert!(!looks_whole(&p).unwrap());
        let mut long = b"%PDF-1.4\n%%EOF".to_vec(); // an early %%EOF (an incremental save) …
        long.resize(200_000, b' '); // … and a file still being written after it
        std::fs::write(&p, &long).unwrap();
        assert!(!looks_whole(&p).unwrap());
        std::fs::write(&p, b"<html>%%EOF").unwrap();
        assert!(!looks_whole(&p).unwrap());
        assert!(looks_whole(&dir.path().join("none.pdf")).is_err());
    }
}
