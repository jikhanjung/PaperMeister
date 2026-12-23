//! One source, one sync: scan → snapshot → upload what the server lacks.
//!
//! A failed upload is not retried here: the next sync's snapshot lists the file as
//! missing again, so it goes then.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use serde_json::{Map, Value};

use crate::client::{self, Server};
use crate::config::SourceConfig;
use crate::hashcache::{HashCache, path_key};
use crate::problems::{self, Problem};
use crate::sent;
use crate::snapshot::{Missing, SnapshotRequest};
use crate::sources::{Scan, directory};

/// A snapshot of more items than this goes first in partial snapshots of this many, then
/// whole: one request each stays inside the server's time limit even when every item
/// changed (a first sync of a library the server imported — devlog 138).
pub const PARTIAL_ITEMS: usize = 500;

/// What a sync tells as it goes. The window and the CLI read the same steps.
#[derive(Clone, Debug)]
pub enum Progress {
    Scanning {
        kind: String,
        place: String,
    },
    /// A file read through (not found in the hash cache).
    Hashing {
        n: u64,
        name: String,
        size: u64,
    },
    Scanned {
        items: usize,
        files: usize,
        hashed: u64,
        cached: u64,
        skipped: usize,
    },
    Registered {
        id: i64,
    },
    /// Before each partial snapshot of a big source.
    Sending {
        done: usize,
        total: usize,
    },
    Snapshot {
        summary: Value,
        missing: usize,
    },
    Uploading {
        total: usize,
        bytes: u64,
        duplicates: usize,
        not_local: usize,
    },
    /// A Zotero download.
    Fetching {
        name: String,
    },
    Uploaded {
        done: usize,
        total: usize,
        name: String,
        size: u64,
        sent: u64,
        elapsed: f64,
    },
    Failed {
        done: usize,
        total: usize,
        name: String,
        size: u64,
        sent: u64,
        elapsed: f64,
        error: String,
    },
    Finished {
        elapsed: f64,
    },
}

pub type Tell<'a> = &'a (dyn Fn(Progress) + Sync);

#[derive(Debug, Default, serde::Serialize)]
pub struct Report {
    pub source: String,
    pub items: usize,
    pub summary: Value,
    pub uploaded: usize,
    pub upload_bytes: u64,
    /// Each file that did not go up and will be tried again: its name, and why.
    pub failed: Vec<String>,
    /// Missing on the server, not here either.
    pub not_local: Vec<String>,
    /// Each file that is no PDF: not sent, and not tried again until it changes.
    pub not_pdf: Vec<String>,
    /// All of these, file by file.
    pub problems: Vec<Problem>,
    pub skipped: Vec<String>,
    pub dry_run: bool,
    pub would_upload: usize,
}

impl Report {
    fn refuse(&mut self, p: Problem) {
        let what = match p.kind.as_str() {
            "html" => "HTML, maybe a web filter's block page",
            "empty" => "empty",
            _ => "no %PDF- header",
        };
        self.not_pdf.push(format!("{}: not a PDF ({what})", p.name));
        self.problems.push(p);
    }
}

/// Why a file did not go up.
enum NotSent {
    NotPdf(&'static str),
    Error(String),
}

impl NotSent {
    fn error(e: impl std::fmt::Display) -> Self {
        NotSent::Error(e.to_string())
    }
}

impl std::fmt::Display for NotSent {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            NotSent::NotPdf(_) => write!(f, "not a PDF"),
            NotSent::Error(e) => write!(f, "{e}"),
        }
    }
}

#[derive(Clone, Debug)]
pub struct Options {
    pub dry_run: bool,
    pub allow_mass_removal: bool,
    pub workers: usize,
    pub partial_items: usize,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            dry_run: false,
            allow_mass_removal: false,
            workers: 3,
            partial_items: PARTIAL_ITEMS,
        }
    }
}

#[derive(Debug)]
pub enum SyncError {
    Server(client::Error),
    /// The source cannot be read (a folder that is not there), or is of a kind this build lacks.
    Source(String),
}

impl std::fmt::Display for SyncError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            SyncError::Server(e) => write!(f, "{e}"),
            SyncError::Source(s) => write!(f, "{s}"),
        }
    }
}

impl std::error::Error for SyncError {}

impl From<client::Error> for SyncError {
    fn from(e: client::Error) -> Self {
        SyncError::Server(e)
    }
}

/// What the server knows the source by: this computer and the folder, or the Zotero library.
pub fn external_id(cfg: &SourceConfig) -> Result<String, SyncError> {
    match cfg.kind.as_str() {
        "directory" => Ok(format!(
            "{}:{}",
            gethostname::gethostname().to_string_lossy(),
            path_key(Path::new(&cfg.path))
        )),
        "zotero" => Ok(format!("zotero:users/{}", cfg.library_id)),
        other => Err(SyncError::Source(format!("unknown source kind {other}"))),
    }
}

pub fn scan_source(
    cfg: &SourceConfig,
    cache: &HashCache,
    on_read: &mut dyn FnMut(&Path, u64),
) -> Result<Scan, SyncError> {
    match cfg.kind.as_str() {
        "directory" => directory::scan(Path::new(&cfg.path), cache, on_read)
            .map_err(|e| SyncError::Source(e.to_string())),
        "zotero" => crate::sources::zotero::scan(cfg, cache, on_read)
            .map_err(|e| SyncError::Source(e.to_string())),
        other => Err(SyncError::Source(format!("unknown source kind {other}"))),
    }
}

fn ensure_registered(server: &Server, cfg: &mut SourceConfig) -> Result<i64, SyncError> {
    let src = server.register_source(&cfg.kind, &cfg.name, &external_id(cfg)?)?;
    let id = src.get("id").and_then(Value::as_i64).ok_or_else(|| {
        SyncError::Source(format!(
            "the server registered the source without an id: {src}"
        ))
    })?;
    cfg.server_id = Some(id);
    Ok(id)
}

/// Sync one source. `cfg.server_id` is set when the server gives the source an id; the
/// caller saves the preferences.
pub fn sync_source(
    server: &Server,
    cfg: &mut SourceConfig,
    cache: &HashCache,
    opts: &Options,
    tell: Tell<'_>,
) -> Result<Report, SyncError> {
    let started = Instant::now();
    let mut report = Report {
        source: cfg.name.clone(),
        dry_run: opts.dry_run,
        ..Report::default()
    };
    let place = if cfg.kind == "directory" {
        cfg.path.clone()
    } else {
        format!("library {}", cfg.library_id)
    };
    tell(Progress::Scanning {
        kind: cfg.kind.clone(),
        place,
    });
    let (hits0, misses0) = (cache.hits(), cache.misses());
    let mut hashed = 0;
    let scan = scan_source(cfg, cache, &mut |path, size| {
        hashed += 1;
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default();
        tell(Progress::Hashing {
            n: hashed,
            name,
            size,
        });
    })?;
    let items = &scan.snapshot.items;
    report.items = items.len();
    report.skipped = scan.skipped.clone();
    tell(Progress::Scanned {
        items: items.len(),
        files: items.iter().map(|it| it.files.len()).sum(),
        hashed: cache.misses() - misses0,
        cached: cache.hits() - hits0,
        skipped: scan.skipped.len(),
    });

    if opts.dry_run {
        let files: Vec<_> = items
            .iter()
            .filter(|it| !it.is_trashed())
            .flat_map(|it| &it.files)
            .collect();
        let sha: Vec<String> = files
            .iter()
            .filter_map(|f| f.sha256.clone().filter(|s| !s.is_empty()))
            .collect();
        let md5: Vec<String> = files
            .iter()
            .filter(|f| !f.md5.is_empty() && f.sha256.as_deref().unwrap_or("").is_empty())
            .map(|f| f.md5.clone())
            .collect();
        let have = server.lookup(&sha, &md5)?;
        report.would_upload = files
            .iter()
            .filter(|f| !f.content_id().is_some_and(|id| have.knows(id)))
            .count();
        return Ok(report);
    }

    let mut source_id = match cfg.server_id.filter(|id| *id != 0) {
        Some(id) => id,
        None => {
            let id = ensure_registered(server, cfg)?;
            tell(Progress::Registered { id });
            id
        }
    };
    let snap = &scan.snapshot;
    let whole = SnapshotRequest {
        source_version: &snap.source_version,
        collections: &snap.collections,
        items: &snap.items,
        allow_mass_removal: opts.allow_mass_removal,
        partial: false,
        keys: None,
    };
    let mut send = |body: &SnapshotRequest<'_>| -> Result<Value, SyncError> {
        match server.snapshot(source_id, body) {
            // Registered under another id, or removed: register again.
            Err(e) if e.status() == Some(404) => {
                source_id = ensure_registered(server, cfg)?;
                Ok(server.snapshot(source_id, body)?)
            }
            other => Ok(other?),
        }
    };

    let mut parts = Vec::new();
    let step = opts.partial_items.max(1);
    if snap.items.len() > step {
        let keys: Vec<String> = snap
            .items
            .iter()
            .filter(|it| !it.is_trashed())
            .map(|it| it.key.clone())
            .collect();
        for (n, piece) in snap.items.chunks(step).enumerate() {
            let start = n * step;
            tell(Progress::Sending {
                done: start,
                total: snap.items.len(),
            });
            let body = SnapshotRequest {
                items: piece,
                partial: true,
                keys: Some(&keys),
                ..whole
            };
            match send(&body) {
                Ok(answer) => parts.push((piece.len(), answer)),
                // A server before partial snapshots: the whole goes in one request, as before.
                Err(SyncError::Server(e)) if e.status() == Some(426) && start == 0 => break,
                Err(e) => return Err(e),
            }
        }
    }
    let result = send(&whole)?;
    report.summary = merge_summaries(&parts, &result);
    let missing: Vec<Missing> = serde_json::from_value(
        result
            .get("missing")
            .cloned()
            .unwrap_or(Value::Array(vec![])),
    )
    .map_err(|e| SyncError::Source(format!("the server's list of missing files: {e}")))?;
    tell(Progress::Snapshot {
        summary: report.summary.clone(),
        missing: missing.len(),
    });

    let failed = upload_missing(
        server,
        cache,
        &scan,
        &missing,
        &mut report,
        tell,
        opts.workers,
    );
    sent::remember(&server.base, source_id, &snap.items, &failed, false);
    problems::replace(&server.base, source_id, &report.problems);
    tell(Progress::Finished {
        elapsed: started.elapsed().as_secs_f64(),
    });
    Ok(report)
}

/// Add the items of `scan` to the source and upload their files — and take nothing away:
/// partial snapshots only, which remove nothing they leave out. What the watcher sends
/// (`watch`); the source has been synced whole before (`cfg.server_id`).
pub fn send_new(
    server: &Server,
    cfg: &SourceConfig,
    cache: &HashCache,
    scan: &Scan,
    workers: usize,
    tell: Tell<'_>,
) -> Result<Report, client::Error> {
    let started = Instant::now();
    let source_id = cfg.server_id.unwrap_or_default();
    let snap = &scan.snapshot;
    let mut report = Report {
        source: cfg.name.clone(),
        items: snap.items.len(),
        skipped: scan.skipped.clone(),
        ..Report::default()
    };
    for piece in snap.items.chunks(PARTIAL_ITEMS) {
        let keys: Vec<String> = piece.iter().map(|it| it.key.clone()).collect();
        // The guard judges the live keys it isn't told of as leaving; here none is.
        server.snapshot(
            source_id,
            &SnapshotRequest {
                source_version: &snap.source_version,
                collections: &snap.collections,
                items: piece,
                allow_mass_removal: true,
                partial: true,
                keys: Some(&keys),
            },
        )?;
    }
    let files: Vec<Missing> = snap
        .items
        .iter()
        .flat_map(|it| {
            it.files.iter().map(|f| Missing {
                item: it.key.clone(),
                key: f.key.clone(),
                filename: f.filename.clone(),
                md5: f.md5.clone(),
                sha256: f.sha256.clone().unwrap_or_default(),
                size: f.size,
            })
        })
        .collect();
    let mut missing = Vec::new();
    if !files.is_empty() {
        let sha: Vec<String> = files
            .iter()
            .filter(|f| !f.sha256.is_empty())
            .map(|f| f.sha256.clone())
            .collect();
        let md5: Vec<String> = files
            .iter()
            .filter(|f| !f.md5.is_empty() && f.sha256.is_empty())
            .map(|f| f.md5.clone())
            .collect();
        let have = server.lookup(&sha, &md5)?;
        missing = files
            .into_iter()
            .filter(|f| {
                let id = if f.sha256.is_empty() {
                    &f.md5
                } else {
                    &f.sha256
                };
                !(have.sha256.contains(id) || have.md5.contains_key(id))
            })
            .collect();
    }
    let failed = upload_missing(server, cache, scan, &missing, &mut report, tell, workers);
    sent::remember(&server.base, source_id, &snap.items, &failed, true);
    let keys = snap.items.iter().map(|it| it.key.as_str()).collect();
    problems::update(&server.base, source_id, &keys, &report.problems);
    tell(Progress::Finished {
        elapsed: started.elapsed().as_secs_f64(),
    });
    Ok(report)
}

/// Upload the files the server lacks, as its `missing` lists them. Returns the keys of the
/// items with a file that did not go up (failed, or not on this computer).
pub fn upload_missing(
    server: &Server,
    cache: &HashCache,
    scan: &Scan,
    missing: &[Missing],
    report: &mut Report,
    tell: Tell<'_>,
    workers: usize,
) -> HashSet<String> {
    // One job per distinct file content: the same bytes under two items go up once — and when
    // they don't, it is told of every file that has them.
    let mut groups: Vec<Vec<&Missing>> = Vec::new();
    let mut at: HashMap<String, usize> = HashMap::new();
    for m in missing {
        let n = *at.entry(m.ident()).or_insert(groups.len());
        if n == groups.len() {
            groups.push(Vec::new());
        }
        groups[n].push(m);
    }
    let marks: HashMap<&str, String> = (scan.snapshot.items.iter())
        .map(|it| (it.key.as_str(), problems::mark(it)))
        .collect();
    let problem = |m: &Missing, kind: &str, why: &str| Problem {
        item: m.item.clone(),
        key: m.key.clone(),
        name: m.display_name().to_owned(),
        kind: kind.to_owned(),
        why: why.to_owned(),
        mark: marks.get(m.item.as_str()).cloned().unwrap_or_default(),
    };
    let mut lost = HashSet::new();
    let (mut jobs, mut duplicates) = (Vec::new(), 0);
    for group in groups {
        let local = (group.iter())
            .find_map(|m| scan.local.get(&(m.item.clone(), m.key.clone())))
            .cloned();
        // Known by its sha256, the local file is the one: no PDF, it does not go. (One known
        // by Zotero's md5 alone is looked at once it is certain which file goes, below.)
        let no_pdf = (local.as_ref())
            .filter(|_| !group[0].sha256.is_empty())
            .and_then(|p| problems::not_a_pdf(p).ok().flatten());
        if local.is_some() && no_pdf.is_none() || local.is_none() && scan.fetch.is_some() {
            duplicates += group.len() - 1;
            jobs.push((group, local));
            continue;
        }
        for m in group {
            lost.insert(m.item.clone());
            if let Some(kind) = no_pdf {
                report.refuse(problem(m, kind, ""));
            } else {
                let name = format!("{}/{}", m.item, m.display_name());
                report.not_local.push(name);
                report.problems.push(problem(m, "absent", ""));
            }
        }
    }

    let upload = |m: &Missing, local: Option<PathBuf>| -> Result<u64, NotSent> {
        let mut path = local;
        if let Some(p) = &path
            && m.sha256.is_empty()
            && !m.md5.is_empty()
            && scan.fetch.is_some()
            && cache.get(p).map(|h| h.md5).unwrap_or_default() != m.md5
        {
            // A stored copy that is not Zotero's file: send Zotero's own instead.
            path = None;
        }
        let (path, fetched) = match path {
            Some(p) => (p, false),
            None => {
                tell(Progress::Fetching {
                    name: m.display_name().to_owned(),
                });
                let fetch = scan
                    .fetch
                    .as_ref()
                    .expect("a job with no local file has a fetch");
                (fetch(&m.item, &m.key).map_err(NotSent::error)?, true)
            }
        };
        let result = (|| {
            if let Some(kind) = problems::not_a_pdf(&path).map_err(NotSent::error)? {
                return Err(NotSent::NotPdf(kind));
            }
            let sha = if m.sha256.is_empty() {
                cache.get(&path).map_err(NotSent::error)?.sha256
            } else {
                m.sha256.clone()
            };
            server.put_blob(&sha, &path).map_err(NotSent::error)?;
            std::fs::metadata(&path)
                .map(|md| md.len())
                .map_err(NotSent::error)
        })();
        if fetched {
            let _ = std::fs::remove_file(&path);
        }
        result
    };

    tell(Progress::Uploading {
        total: jobs.len(),
        bytes: jobs.iter().map(|(g, _)| g[0].size.unwrap_or(0)).sum(),
        duplicates,
        not_local: report.not_local.len(),
    });
    let total = jobs.len();
    let up_started = Instant::now();
    let queue = Mutex::new(jobs.into_iter().collect::<std::collections::VecDeque<_>>());
    let done = AtomicUsize::new(0);
    let (tx, rx) = std::sync::mpsc::channel::<(Vec<&Missing>, Result<u64, NotSent>)>();
    std::thread::scope(|s| {
        for _ in 0..workers.clamp(1, 4) {
            let tx = tx.clone();
            let (queue, upload) = (&queue, &upload);
            s.spawn(move || {
                loop {
                    let next = queue.lock().unwrap_or_else(|e| e.into_inner()).pop_front();
                    let Some((group, local)) = next else { break };
                    let result = upload(group[0], local);
                    if tx.send((group, result)).is_err() {
                        break;
                    }
                }
            });
        }
        drop(tx);
        for (group, result) in rx {
            let m = group[0];
            let n = done.fetch_add(1, Ordering::Relaxed) + 1;
            let name = m.display_name().to_owned();
            let elapsed = up_started.elapsed().as_secs_f64();
            match result {
                Ok(size) => {
                    report.upload_bytes += size;
                    report.uploaded += 1;
                    tell(Progress::Uploaded {
                        done: n,
                        total,
                        name,
                        size,
                        sent: report.upload_bytes,
                        elapsed,
                    });
                }
                Err(why) => {
                    // One bad file must not stop the rest; the next sync retries it.
                    let error = why.to_string();
                    for m in &group {
                        lost.insert(m.item.clone());
                        match &why {
                            NotSent::NotPdf(kind) => report.refuse(problem(m, kind, "")),
                            NotSent::Error(e) => {
                                report.failed.push(format!("{}: {e}", m.display_name()));
                                report.problems.push(problem(m, "failed", e));
                            }
                        }
                    }
                    tell(Progress::Failed {
                        done: n,
                        total,
                        name,
                        size: m.size.unwrap_or(0),
                        sent: report.upload_bytes,
                        elapsed,
                        error,
                    });
                }
            }
        }
    });
    lost
}

/// One summary for the sync: what the partial snapshots changed plus what the final one
/// did. An item a piece changed, the final snapshot finds unchanged — so each piece's
/// changed items (its size less its unchanged) come off that count.
pub fn merge_summaries(parts: &[(usize, Value)], last: &Value) -> Value {
    let section = |v: &Value, k: &str| -> Map<String, Value> {
        v.get(k)
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default()
    };
    let num = |v: Option<&Value>| v.and_then(Value::as_i64).unwrap_or(0);
    let mut out: HashMap<&str, Map<String, Value>> = ["collections", "items", "files"]
        .into_iter()
        .map(|k| (k, section(last, k)))
        .collect();
    for (size, part) in parts {
        for k in ["collections", "items", "files"] {
            let target = out.get_mut(k).expect("three sections");
            for (name, n) in section(part, k) {
                if name != "unchanged" && name != "missing" {
                    let sum = num(target.get(&name)) + num(Some(&n));
                    target.insert(name, Value::from(sum));
                }
            }
        }
        let items = out.get_mut("items").expect("items");
        let unchanged = num(items.get("unchanged"))
            - (*size as i64 - num(section(part, "items").get("unchanged")));
        items.insert("unchanged".to_owned(), Value::from(unchanged));
    }
    let items = out.get_mut("items").expect("items");
    let unchanged = num(items.get("unchanged")).max(0);
    items.insert("unchanged".to_owned(), Value::from(unchanged));
    Value::Object(
        out.into_iter()
            .map(|(k, v)| (k.to_owned(), Value::Object(v)))
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn merged_summary_counts_an_item_a_piece_changed_once() {
        let zero = json!({"added": 0, "updated": 0, "removed": 0, "revived": 0});
        let with = |extra: Value| {
            let mut m = zero.as_object().unwrap().clone();
            m.extend(extra.as_object().unwrap().clone());
            Value::Object(m)
        };
        let part = json!({"collections": with(json!({"added": 2})), "items": with(json!({"updated": 3, "unchanged": 1})),
            "files": {"added": 0, "removed": 0, "linked": 0, "missing": 0}});
        let last = json!({"collections": zero, "items": with(json!({"removed": 1, "unchanged": 7})),
            "files": {"added": 0, "removed": 1, "linked": 0, "missing": 2}});
        let out = merge_summaries(&[(4, part)], &last);
        assert_eq!(
            out["items"],
            json!({"added": 0, "updated": 3, "removed": 1, "revived": 0, "unchanged": 4})
        );
        assert_eq!(out["collections"]["added"], 2);
        assert_eq!(out["files"], last["files"]);
    }
}
