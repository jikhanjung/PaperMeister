//! A Zotero library as a source.
//!
//! Collections are Zotero collections (by key). An item is a regular (parent) item, or a
//! PDF attachment with no parent — then the attachment is its own item. Its files are its
//! PDF attachments, each with the md5 Zotero keeps for it; when the local Zotero data
//! folder has the file (`storage/<attachment key>/`), the sha256 is sent too and the bytes
//! go up from there. Otherwise a file the server lacks is downloaded through the Web API —
//! only those.
//!
//! The library is cached in the data dir (`zotero/<library>.json`, the same file as the
//! Python pmsync 0.5's) and kept current by library version: unchanged → no item calls;
//! changed → `items?since=`, `deleted?since=`. `/items` leaves out trashed items, so the
//! trash keys are fetched whole every time (small) and the cached copy of a trashed item
//! goes out flagged `trashed`.
//!
//! The Web API v3 is called directly (the Python client used pyzotero), with its manners:
//! pages of 100 followed by the `Link` header, `Backoff` and `Retry-After` waited out, a
//! 429 asked again up to three times.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use super::Scan;
use crate::config::{SourceConfig, data_dir, python_json, write_replace};
use crate::hashcache::HashCache;
use crate::snapshot::{Collection, FileEntry, Item};

const SKIP_TYPES: [&str; 3] = ["attachment", "note", "annotation"];
/// Item fields that name where it was published; the first non-empty wins.
const JOURNAL_FIELDS: [&str; 7] = [
    "publicationTitle",
    "bookTitle",
    "proceedingsTitle",
    "websiteTitle",
    "university",
    "publisher",
    "institution",
];
const LINK_MODES: [&str; 3] = ["imported_file", "imported_url", "linked_file"];

/// What a Zotero call can end in.
#[derive(Debug)]
pub enum ZoteroError {
    Http {
        status: u16,
        body: String,
    },
    Transport(String),
    /// The file endpoint answered, but not with a PDF (KOPRI's web filter, devlog 116).
    NotAPdf(String),
    Io(io::Error),
    Bad(String),
    /// The source's settings name something the library lacks (a collection).
    Settings(String),
}

impl std::fmt::Display for ZoteroError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ZoteroError::Http { status, body } => write!(
                f,
                "Zotero: {status}: {}",
                body.chars().take(200).collect::<String>()
            ),
            ZoteroError::Transport(e) => write!(f, "Zotero: {e}"),
            ZoteroError::NotAPdf(why) => write!(f, "{why}"),
            ZoteroError::Io(e) => write!(f, "{e}"),
            ZoteroError::Bad(why) => write!(f, "Zotero: {why}"),
            ZoteroError::Settings(why) => write!(f, "{why}"),
        }
    }
}

impl std::error::Error for ZoteroError {}

impl From<io::Error> for ZoteroError {
    fn from(e: io::Error) -> Self {
        ZoteroError::Io(e)
    }
}

impl ZoteroError {
    /// Worth asking again: a dropped connection, a timeout, a 5xx, a page that is not the PDF.
    /// Not a 4xx (404: the file was never uploaded) and not 429 (that one is waited out).
    fn transient(&self) -> bool {
        match self {
            ZoteroError::Http { status, .. } => matches!(status, 500 | 502 | 503 | 504),
            ZoteroError::Transport(_) | ZoteroError::NotAPdf(_) => true,
            _ => false,
        }
    }
}

pub type ZResult<T> = Result<T, ZoteroError>;

/// What the scan needs from Zotero. Tests give a fake.
pub trait ZoteroApi: Send + Sync {
    fn version(&self) -> ZResult<i64>;
    /// The data of every item changed since that version (all, with none); not the trashed.
    fn items(&self, since: Option<i64>) -> ZResult<Vec<Value>>;
    fn collections(&self) -> ZResult<Vec<Value>>;
    fn trash_keys(&self) -> ZResult<HashSet<String>>;
    /// `{items: [...], collections: [...], ...}` deleted for good since that version.
    fn deleted(&self, since: i64) -> ZResult<Value>;
    /// The attachment's file into `dest`, checked to be a PDF.
    fn download(&self, attachment_key: &str, dest: &Path) -> ZResult<()>;
}

// ── the Web API ───────────────────────────────────────────────────────────────────────

/// Where the Web API is; `PMSYNC_ZOTERO_API` replaces it for the server's contract tests.
pub fn api_base() -> String {
    std::env::var("PMSYNC_ZOTERO_API")
        .ok()
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| "https://api.zotero.org".to_owned())
}

const TIMEOUT: Duration = Duration::from_secs(30);
const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(180);
const PAGE_MAX: u64 = 64 * 1024 * 1024;
/// A 429 is asked again this many times in all (pyzotero's MAX_RETRY_ATTEMPTS).
const RATE_LIMIT_ATTEMPTS: usize = 3;
/// A transient failure: this many attempts, with these pauses between (the desktop's).
const ATTEMPTS: usize = 3;
const DELAYS: [Duration; 2] = [Duration::from_secs(2), Duration::from_secs(5)];

pub struct WebApi {
    base: String,
    prefix: String,
    key: String,
    agent: ureq::Agent,
    /// Not before this: the server asked for a pause (`Backoff`, `Retry-After`).
    backoff_until: Mutex<Option<Instant>>,
    delays: [Duration; 2],
}

impl WebApi {
    pub fn new(library_id: &str, api_key: &str) -> Self {
        let config = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .user_agent(format!("PaperMeisterSync/{}", crate::VERSION))
            .tls_config(crate::client::tls_config())
            .build();
        Self {
            base: api_base().trim_end_matches('/').to_owned(),
            prefix: format!("/users/{library_id}"),
            key: api_key.to_owned(),
            agent: config.into(),
            backoff_until: Mutex::new(None),
            delays: DELAYS,
        }
    }

    /// No pauses between attempts (tests).
    pub fn without_delays(mut self) -> Self {
        self.delays = [Duration::ZERO; 2];
        self
    }

    fn wait_out_backoff(&self) {
        let until = *self.backoff_until.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(t) = until {
            let now = Instant::now();
            if t > now {
                std::thread::sleep(t - now);
            }
        }
    }

    fn note_backoff(&self, resp: &ureq::http::Response<ureq::Body>) {
        let header = |name: &str| {
            resp.headers()
                .get(name)
                .and_then(|v| v.to_str().ok())
                .and_then(|v| v.trim().parse::<f64>().ok())
        };
        if let Some(secs) = header("backoff").or_else(|| header("retry-after")) {
            let until = Instant::now() + Duration::from_secs_f64(secs.clamp(0.0, 3600.0));
            *self.backoff_until.lock().unwrap_or_else(|e| e.into_inner()) = Some(until);
        }
    }

    /// One GET, with the backoff, the 429 retries and the transient retries.
    fn get(&self, url: &str, timeout: Duration) -> ZResult<ureq::http::Response<ureq::Body>> {
        let mut rate_limited = 0;
        let mut attempt = 0;
        loop {
            self.wait_out_backoff();
            let started = Instant::now();
            let sent = self
                .agent
                .get(url)
                .header("Zotero-API-Key", &self.key)
                .header("Zotero-API-Version", "3")
                .config()
                .timeout_global(Some(timeout))
                .build()
                .call();
            let sent = crate::logged("GET", url, started, sent);
            let result: ZResult<()> = match sent {
                Ok(resp) => {
                    self.note_backoff(&resp);
                    let status = resp.status().as_u16();
                    if status == 429 {
                        rate_limited += 1;
                        if rate_limited < RATE_LIMIT_ATTEMPTS {
                            if self
                                .backoff_until
                                .lock()
                                .unwrap_or_else(|e| e.into_inner())
                                .is_none()
                            {
                                std::thread::sleep(self.delays[1]);
                            }
                            continue;
                        }
                        return Err(ZoteroError::Bad(format!(
                            "still rate-limited after {RATE_LIMIT_ATTEMPTS} attempts; try again later"
                        )));
                    }
                    if status >= 400 {
                        let mut resp = resp;
                        let body = resp
                            .body_mut()
                            .with_config()
                            .limit(64 * 1024)
                            .read_to_string()
                            .unwrap_or_default();
                        Err(ZoteroError::Http { status, body })
                    } else {
                        return Ok(resp);
                    }
                }
                Err(e) => Err(ZoteroError::Transport(e.to_string())),
            };
            let err = result.expect_err("success returned above");
            attempt += 1;
            if attempt >= ATTEMPTS || !err.transient() {
                return Err(err);
            }
            std::thread::sleep(self.delays[(attempt - 1).min(1)]);
        }
    }

    fn url(&self, path: &str, query: &str) -> String {
        format!("{}{}{}{}", self.base, self.prefix, path, query)
    }

    fn json(mut resp: ureq::http::Response<ureq::Body>) -> ZResult<Value> {
        let bytes = resp
            .body_mut()
            .with_config()
            .limit(PAGE_MAX)
            .read_to_vec()
            .map_err(|e| ZoteroError::Transport(e.to_string()))?;
        serde_json::from_slice(&bytes).map_err(|e| ZoteroError::Bad(format!("not JSON: {e}")))
    }

    /// Every page of a list, following `Link: <…>; rel="next"`; each entry's `data`.
    fn everything(&self, first: String) -> ZResult<Vec<Value>> {
        let mut out = Vec::new();
        let mut url = Some(first);
        while let Some(u) = url.take() {
            let resp = self.get(&u, TIMEOUT)?;
            url = next_link(
                resp.headers()
                    .get("link")
                    .and_then(|v| v.to_str().ok())
                    .unwrap_or(""),
            );
            match Self::json(resp)? {
                Value::Array(entries) => out.extend(
                    entries
                        .into_iter()
                        .map(|mut e| e.get_mut("data").map(Value::take).unwrap_or(e)),
                ),
                other => return Err(ZoteroError::Bad(format!("expected a list, got {other}"))),
            }
        }
        Ok(out)
    }
}

/// The `rel="next"` URL of a `Link` header.
pub fn next_link(header: &str) -> Option<String> {
    header.split(',').find_map(|part| {
        let (url, params) = part.split_once(';')?;
        params
            .split(';')
            .any(|p| p.trim().replace(' ', "") == "rel=\"next\"")
            .then(|| {
                url.trim()
                    .trim_start_matches('<')
                    .trim_end_matches('>')
                    .to_owned()
            })
    })
}

impl ZoteroApi for WebApi {
    fn version(&self) -> ZResult<i64> {
        let resp = self.get(&self.url("/items", "?format=keys&limit=1"), TIMEOUT)?;
        resp.headers()
            .get("last-modified-version")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.trim().parse().ok())
            .ok_or_else(|| ZoteroError::Bad("no Last-Modified-Version".to_owned()))
    }

    fn items(&self, since: Option<i64>) -> ZResult<Vec<Value>> {
        let since = since.map_or(String::new(), |v| format!("&since={v}"));
        self.everything(self.url(
            "/items",
            &format!("?format=json&limit=100&locale=en-US{since}"),
        ))
    }

    fn collections(&self) -> ZResult<Vec<Value>> {
        self.everything(self.url("/collections", "?format=json&limit=100&locale=en-US"))
    }

    fn trash_keys(&self) -> ZResult<HashSet<String>> {
        let mut resp = self.get(&self.url("/items/trash", "?format=keys"), TIMEOUT)?;
        let text = resp
            .body_mut()
            .with_config()
            .limit(PAGE_MAX)
            .read_to_string()
            .map_err(|e| ZoteroError::Transport(e.to_string()))?;
        Ok(text
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty())
            .map(str::to_owned)
            .collect())
    }

    fn deleted(&self, since: i64) -> ZResult<Value> {
        Self::json(self.get(&self.url("/deleted", &format!("?since={since}")), TIMEOUT)?)
    }

    /// Streamed to `<dest>.part`; the first KiB must hold `%PDF-` (where readers look). A page
    /// that is not a PDF is asked for again, like a dropped connection or a 5xx.
    fn download(&self, attachment_key: &str, dest: &Path) -> ZResult<()> {
        let url = self.url(
            &format!("/items/{}/file", attachment_key.to_uppercase()),
            "",
        );
        let part = dest.with_extension("part");
        let mut attempt = 0;
        loop {
            let result = (|| {
                let mut resp = self.get(&url, DOWNLOAD_TIMEOUT)?;
                let mut reader = resp.body_mut().with_config().reader();
                let mut file = std::fs::File::create(&part)?;
                let mut head = Vec::with_capacity(1024);
                let mut buf = vec![0u8; 1 << 16];
                loop {
                    let n = reader
                        .read(&mut buf)
                        .map_err(|e| ZoteroError::Transport(e.to_string()))?;
                    if n == 0 {
                        break;
                    }
                    if head.len() < 1024 {
                        let take = (1024 - head.len()).min(n);
                        head.extend_from_slice(&buf[..take]);
                    }
                    file.write_all(&buf[..n])?;
                }
                file.flush()?;
                drop(file);
                if !looks_like_pdf(&head) {
                    let size = std::fs::metadata(&part).map_or(0, |m| m.len());
                    let _ = std::fs::remove_file(&part);
                    return Err(ZoteroError::NotAPdf(not_a_pdf(attachment_key, &head, size)));
                }
                std::fs::rename(&part, dest)?;
                Ok(())
            })();
            match result {
                Ok(()) => return Ok(()),
                Err(e) => {
                    let _ = std::fs::remove_file(&part);
                    attempt += 1;
                    // `get` already asked again for the transport and 5xx ones.
                    if attempt >= ATTEMPTS || !matches!(e, ZoteroError::NotAPdf(_)) {
                        return Err(e);
                    }
                    std::thread::sleep(self.delays[(attempt - 1).min(1)]);
                }
            }
        }
    }
}

/// `%PDF-` within the first 1024 bytes (the desktop's `file_utils.looks_like_pdf`).
pub fn looks_like_pdf(head: &[u8]) -> bool {
    head[..head.len().min(1024)]
        .windows(5)
        .any(|w| w == b"%PDF-")
}

/// The desktop's `NotAPdfError` text.
fn not_a_pdf(key: &str, head: &[u8], size: u64) -> String {
    let why = if size == 0 {
        "empty body — file likely missing from Zotero web storage".to_owned()
    } else if head.iter().find(|b| !b.is_ascii_whitespace()) == Some(&b'<') {
        "HTML — a web filter block page?".to_owned()
    } else {
        format!(
            "starts {:?}",
            String::from_utf8_lossy(&head[..head.len().min(16)])
        )
    };
    format!("{key}: not a PDF ({size} bytes, {why})")
}

// ── the cache ─────────────────────────────────────────────────────────────────────────

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Library {
    pub version: Option<i64>,
    /// Key → data, in the order Zotero gave them (as Python's dict keeps them).
    #[serde(default)]
    pub items: Map<String, Value>,
    #[serde(default)]
    pub collections: Vec<Value>,
    #[serde(default)]
    pub trash: Vec<String>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

pub fn cache_path(cfg: &SourceConfig) -> PathBuf {
    data_dir()
        .join("zotero")
        .join(format!("{}.json", cfg.library_id))
}

/// The library's items and collections, current as of now.
pub fn refresh(cfg: &SourceConfig, api: &dyn ZoteroApi) -> ZResult<Library> {
    let path = cache_path(cfg);
    let mut lib: Library = match std::fs::read(&path) {
        Ok(bytes) => serde_json::from_slice(&bytes)
            .map_err(|e| ZoteroError::Bad(format!("{}: {e}", path.display())))?,
        Err(e) if e.kind() == io::ErrorKind::NotFound => Library::default(),
        Err(e) => return Err(e.into()),
    };
    let version = api.version()?;
    if Some(version) != lib.version {
        let since = lib.version;
        for data in api.items(since)? {
            if let Some(key) = data.get("key").and_then(Value::as_str) {
                lib.items.insert(key.to_owned(), data);
            }
        }
        if let Some(since) = since {
            let gone = api.deleted(since)?;
            for key in gone
                .get("items")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
            {
                if let Some(k) = key.as_str() {
                    lib.items.shift_remove(k);
                }
            }
        }
        lib.collections = api.collections()?;
        lib.version = Some(version);
    }
    let mut trash: Vec<String> = api.trash_keys()?.into_iter().collect();
    trash.sort();
    lib.trash = trash;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    write_replace(&path, &python_json(&lib)?)?;
    Ok(lib)
}

// ── the snapshot ──────────────────────────────────────────────────────────────────────

fn s<'a>(data: &'a Value, key: &str) -> &'a str {
    data.get(key).and_then(Value::as_str).unwrap_or("")
}

/// Python's truth of a JSON value.
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// `\b(1[5-9]\d\d|20\d\d)\b`: the first year-like number in a Zotero date.
pub fn year(date: &str) -> String {
    let chars: Vec<char> = date.chars().collect();
    let word = |c: Option<&char>| c.is_some_and(|c| c.is_alphanumeric() || *c == '_');
    for i in 0..chars.len().saturating_sub(3) {
        let four: String = chars[i..i + 4].iter().collect();
        if !four.chars().all(|c| c.is_ascii_digit()) {
            continue;
        }
        let before = if i == 0 { None } else { chars.get(i - 1) };
        if word(before) || word(chars.get(i + 4)) {
            continue;
        }
        let ok = (four.starts_with('1')
            && ('5'..='9').contains(&four.chars().nth(1).unwrap_or('0')))
            || four.starts_with("20");
        if ok {
            return four;
        }
    }
    String::new()
}

fn is_pdf(att: &Value) -> bool {
    let name = if s(att, "filename").is_empty() {
        s(att, "path")
    } else {
        s(att, "filename")
    };
    s(att, "contentType") == "application/pdf" || name.to_lowercase().ends_with(".pdf")
}

fn local_file(att: &Value, zotero_dir: Option<&Path>) -> Option<PathBuf> {
    if s(att, "linkMode") == "linked_file" {
        let p = PathBuf::from(s(att, "path"));
        // "attachments:" base directories are not resolved.
        return (p.is_absolute() && p.is_file()).then_some(p);
    }
    let (dir, name) = (zotero_dir?, s(att, "filename"));
    if name.is_empty() {
        return None;
    }
    let p = dir.join("storage").join(s(att, "key")).join(name);
    p.is_file().then_some(p)
}

/// The attachment in a `storage/`-like folder: under its own name, or the folder's only
/// PDF (the desktop's `pdf_cache` may name it differently).
fn stored_file(att: &Value, storage_dir: Option<&Path>) -> Option<PathBuf> {
    let folder = storage_dir?.join(s(att, "key"));
    let name = s(att, "filename");
    if !name.is_empty() && folder.join(name).is_file() {
        return Some(folder.join(name));
    }
    let pdfs: Vec<PathBuf> = std::fs::read_dir(&folder)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.extension()
                    .is_some_and(|x| x.to_string_lossy().eq_ignore_ascii_case("pdf"))
        })
        .collect();
    if pdfs.len() == 1 {
        pdfs.into_iter().next()
    } else {
        None
    }
}

/// A collection and those below it, for choosing (the window's Zotero dialog).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CollectionNode {
    pub key: String,
    pub name: String,
    pub children: Vec<CollectionNode>,
}

/// The library's collections as Zotero shows them: a tree, each level by name. A collection
/// whose parent is not in the list goes at the top.
pub fn collection_tree(collections: &[Value]) -> Vec<CollectionNode> {
    let keys: HashSet<&str> = collections.iter().map(|c| s(c, "key")).collect();
    let mut below: HashMap<&str, Vec<&Value>> = HashMap::new();
    for c in collections {
        let parent = s(c, "parentCollection");
        let parent = if keys.contains(parent) { parent } else { "" };
        below.entry(parent).or_default().push(c);
    }
    fn build(
        parent: &str,
        below: &HashMap<&str, Vec<&Value>>,
        seen: &mut HashSet<String>,
    ) -> Vec<CollectionNode> {
        let mut out = Vec::new();
        for c in below.get(parent).into_iter().flatten() {
            let key = s(c, "key");
            if !seen.insert(key.to_owned()) {
                continue; // a loop in bad data ends here
            }
            let children = build(key, below, seen);
            out.push(CollectionNode {
                key: key.to_owned(),
                name: s(c, "name").to_owned(),
                children,
            });
        }
        out.sort_by_key(|n| n.name.to_lowercase());
        out
    }
    build("", &below, &mut HashSet::new())
}

/// How a collection's box shows. Only collections with none below them are ticked for
/// themselves; one with some below shows what is ticked there.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tick {
    Off,
    /// Some of those below, not all: neither ticked nor not.
    Part,
    On,
}

/// `ticked`: the keys of the ticked collections that have none below them.
pub fn tick(node: &CollectionNode, ticked: &BTreeSet<String>) -> Tick {
    if node.children.is_empty() {
        return if ticked.contains(&node.key) {
            Tick::On
        } else {
            Tick::Off
        };
    }
    let first = tick(&node.children[0], ticked);
    if node.children[1..].iter().all(|c| tick(c, ticked) == first) {
        first
    } else {
        Tick::Part
    }
}

/// Tick (or not) these collections and all below them.
pub fn set_ticks(nodes: &[CollectionNode], ticked: &mut BTreeSet<String>, on: bool) {
    for n in nodes {
        if !n.children.is_empty() {
            set_ticks(&n.children, ticked, on);
        } else if on {
            ticked.insert(n.key.clone());
        } else {
            ticked.remove(&n.key);
        }
    }
}

/// What the ticks mean for `SourceConfig.collections`, as (key, name): empty for all of them
/// (the whole library), else each wholly ticked collection without those below it, which go
/// with it. None when nothing is ticked — an empty list would send everything.
pub fn choice(tree: &[CollectionNode], ticked: &BTreeSet<String>) -> Option<Vec<(String, String)>> {
    fn walk(nodes: &[CollectionNode], ticked: &BTreeSet<String>, out: &mut Vec<(String, String)>) {
        for n in nodes {
            match tick(n, ticked) {
                Tick::On => out.push((n.key.clone(), n.name.clone())),
                Tick::Part => walk(&n.children, ticked, out),
                Tick::Off => {}
            }
        }
    }
    if tree.iter().all(|n| tick(n, ticked) == Tick::On) {
        return Some(Vec::new());
    }
    let mut out = Vec::new();
    walk(tree, ticked, &mut out);
    (!out.is_empty()).then_some(out)
}

/// The collections of a user library, straight from the Web API (no cache: the dialog asks
/// before there is a source).
pub fn list_collections(library_id: &str, api_key: &str) -> ZResult<Vec<Value>> {
    WebApi::new(library_id, api_key).collections()
}

/// Zotero's own data folder where it puts it by default (`~/Zotero`, on Windows
/// `%USERPROFILE%\Zotero`), if it is there with its `storage/`.
pub fn default_data_dir() -> Option<PathBuf> {
    let dir = dirs::home_dir()?.join("Zotero");
    dir.join("storage").is_dir().then_some(dir)
}

/// Keys of the collections to send: the chosen ones (by key or name) and all below them;
/// every collection when nothing is chosen. An unknown name is an error — a typo must not
/// quietly sync nothing (and then remove everything).
pub fn chosen_collections(
    collections: &[Value],
    wanted: &[String],
) -> Result<HashSet<String>, String> {
    let keys: HashSet<String> = collections.iter().map(|c| s(c, "key").to_owned()).collect();
    if wanted.is_empty() {
        return Ok(keys);
    }
    let mut by_name: HashMap<&str, Vec<&str>> = HashMap::new();
    let mut children: HashMap<&str, Vec<&str>> = HashMap::new();
    for c in collections {
        by_name.entry(s(c, "name")).or_default().push(s(c, "key"));
        let parent = s(c, "parentCollection");
        if !parent.is_empty() {
            children.entry(parent).or_default().push(s(c, "key"));
        }
    }
    let mut stack: Vec<&str> = Vec::new();
    for w in wanted {
        if keys.contains(w) {
            stack.push(w);
        } else if let Some(found) = by_name.get(w.as_str()) {
            stack.extend(found);
        } else {
            return Err(format!("no Zotero collection '{w}'"));
        }
    }
    let mut out = HashSet::new();
    while let Some(k) = stack.pop() {
        if out.insert(k.to_owned()) {
            stack.extend(children.get(k).into_iter().flatten());
        }
    }
    Ok(out)
}

/// Scan through the Web API with the source's key.
pub fn scan(
    cfg: &SourceConfig,
    cache: &HashCache,
    on_read: &mut dyn FnMut(&Path, u64),
) -> ZResult<Scan> {
    let api: Arc<dyn ZoteroApi> = Arc::new(WebApi::new(&cfg.library_id, &cfg.api_key));
    scan_with(cfg, cache, api, on_read)
}

pub fn scan_with(
    cfg: &SourceConfig,
    cache: &HashCache,
    api: Arc<dyn ZoteroApi>,
    on_read: &mut dyn FnMut(&Path, u64),
) -> ZResult<Scan> {
    let lib = refresh(cfg, api.as_ref())?;
    let trash: HashSet<&str> = lib.trash.iter().map(String::as_str).collect();
    let zotero_dir = (!cfg.zotero_dir.is_empty()).then(|| PathBuf::from(&cfg.zotero_dir));
    let storage_dir = (!cfg.storage_dir.is_empty()).then(|| PathBuf::from(&cfg.storage_dir));
    let mut out = Scan::default();

    let mut attachments: HashMap<&str, Vec<&Value>> = HashMap::new();
    let (mut parents, mut standalone) = (Vec::new(), Vec::new());
    for data in lib.items.values() {
        let kind = s(data, "itemType");
        if kind == "attachment" {
            if !LINK_MODES.contains(&s(data, "linkMode")) || !is_pdf(data) {
                continue;
            }
            let parent = s(data, "parentItem");
            if !parent.is_empty() {
                if trash.contains(s(data, "key")) || truthy(data.get("deleted")) {
                    // A file in Zotero's trash is no longer the item's. /items stops listing
                    // it, so the cache keeps the copy from before; only the trash keys say so.
                    continue;
                }
                attachments.entry(parent).or_default().push(data);
            } else {
                standalone.push(data);
            }
        } else if !SKIP_TYPES.contains(&kind) {
            parents.push(data);
        }
    }

    let coll_keys =
        chosen_collections(&lib.collections, &cfg.collections).map_err(ZoteroError::Settings)?;
    let chosen = !cfg.collections.is_empty();
    let in_colls = |data: &Value| -> Vec<String> {
        data.get("collections")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .filter(|k| coll_keys.contains(*k))
            .map(str::to_owned)
            .collect()
    };
    let wanted = |data: &&Value| !chosen || !in_colls(data).is_empty();

    let mut file_entry = |item_key: &str, att: &Value, out: &mut Scan| -> FileEntry {
        let key = s(att, "key");
        let filename = if s(att, "filename").is_empty() {
            key
        } else {
            s(att, "filename")
        };
        let mut entry = FileEntry {
            key: key.to_owned(),
            filename: filename.to_owned(),
            sha256: None,
            md5: s(att, "md5").to_owned(),
            size: None,
        };
        let mut local = local_file(att, zotero_dir.as_deref());
        if local.is_none()
            && let Some(stored) = stored_file(att, storage_dir.as_deref())
        {
            if !entry.md5.is_empty() {
                // Zotero's md5 is enough to match it on the server; read only if it has to go up.
                out.local
                    .insert((item_key.to_owned(), key.to_owned()), stored);
                return entry;
            }
            local = Some(stored);
        }
        if let Some(path) = local {
            match cache.get_with(&path, |p, size| on_read(p, size)) {
                Ok(h) => {
                    entry.sha256 = Some(h.sha256);
                    entry.md5 = h.md5;
                    entry.size = Some(h.size);
                    out.local
                        .insert((item_key.to_owned(), key.to_owned()), path);
                }
                Err(e) => out.skipped.push(format!("{}: {e}", path.display())),
            }
        }
        entry
    };

    let mut items = Vec::new();
    parents.retain(wanted);
    parents.sort_by_key(|d| s(d, "key"));
    for data in parents {
        let key = s(data, "key");
        let journal = JOURNAL_FIELDS
            .iter()
            .map(|f| s(data, f))
            .find(|v| !v.is_empty())
            .unwrap_or("");
        let creators: Vec<Value> = data
            .get("creators")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter(|c| c.is_object())
            .cloned()
            .collect();
        let field = |name: &str| {
            data.get(name)
                .cloned()
                .unwrap_or(Value::String(String::new()))
        };
        let mut extra = Map::new();
        extra.insert("creators".into(), Value::Array(creators));
        extra.insert("year".into(), Value::String(year(s(data, "date"))));
        extra.insert("date".into(), field("date"));
        extra.insert("journal".into(), Value::String(journal.to_owned()));
        extra.insert("volume".into(), field("volume"));
        extra.insert("issue".into(), field("issue"));
        extra.insert("pages".into(), field("pages"));
        extra.insert("doi".into(), field("DOI"));
        let mut atts = attachments.get(key).cloned().unwrap_or_default();
        atts.sort_by_key(|a| s(a, "key"));
        let files = atts.iter().map(|a| file_entry(key, a, &mut out)).collect();
        items.push(Item {
            key: key.to_owned(),
            item_type: s(data, "itemType").to_owned(),
            title: s(data, "title").to_owned(),
            collections: in_colls(data),
            files,
            trashed: Some(trash.contains(key) || truthy(data.get("deleted"))),
            extra,
        });
    }
    standalone.retain(wanted);
    standalone.sort_by_key(|d| s(d, "key"));
    for att in standalone {
        let key = s(att, "key");
        let name = if s(att, "filename").is_empty() {
            key
        } else {
            s(att, "filename")
        };
        let title = if s(att, "title").is_empty() {
            name
        } else {
            s(att, "title")
        };
        let file = file_entry(key, att, &mut out);
        items.push(Item {
            key: key.to_owned(),
            item_type: "attachment".to_owned(),
            title: title.to_owned(),
            collections: in_colls(att),
            files: vec![file],
            trashed: Some(trash.contains(key) || truthy(att.get("deleted"))),
            extra: Map::new(),
        });
    }

    let mut collections: Vec<Collection> = lib
        .collections
        .iter()
        .filter(|c| coll_keys.contains(s(c, "key")))
        .map(|c| Collection {
            key: s(c, "key").to_owned(),
            name: s(c, "name").to_owned(),
            parent: s(c, "parentCollection").to_owned(),
        })
        .collect();
    // A parent we don't send (outside the chosen ones, or deleted mid-fetch): hang it at the top.
    for c in &mut collections {
        if !c.parent.is_empty() && !coll_keys.contains(&c.parent) {
            c.parent.clear();
        }
    }
    out.snapshot.source_version = format!("zotero:{}", lib.version.unwrap_or_default());
    out.snapshot.collections = collections;
    out.snapshot.items = items;
    out.fetch = Some(Box::new(move |_item, file_key| {
        let dest = data_dir().join("downloads").join(format!("{file_key}.pdf"));
        if let Some(parent) = dest.parent() {
            std::fs::create_dir_all(parent)?;
        }
        api.download(file_key, &dest).map_err(|e| match e {
            ZoteroError::Io(io) => io,
            other => io::Error::other(other.to_string()),
        })?;
        Ok(dest)
    }));
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_ticks_say_what_goes() {
        let cols = [
            json!({"key": "P", "name": "Palaeozoic", "parentCollection": false}),
            json!({"key": "C", "name": "Cambrian", "parentCollection": "P"}),
            json!({"key": "O", "name": "Ordovician", "parentCollection": "P"}),
            json!({"key": "O1", "name": "Early", "parentCollection": "O"}),
            json!({"key": "O2", "name": "Late", "parentCollection": "O"}),
            json!({"key": "A", "name": "Algae", "parentCollection": false}),
        ];
        let tree = collection_tree(&cols);
        let (algae, palaeozoic) = (&tree[0], &tree[1]);
        let keys = |t: &BTreeSet<String>| {
            choice(&tree, t).map(|c| c.into_iter().map(|(k, _)| k).collect::<Vec<_>>())
        };
        let mut on = BTreeSet::new();
        assert_eq!(keys(&on), None); // nothing: not the empty list, which is everything
        set_ticks(&tree, &mut on, true);
        assert_eq!(
            (tick(algae, &on), tick(palaeozoic, &on)),
            (Tick::On, Tick::On)
        );
        assert_eq!(keys(&on), Some(vec![])); // all: the whole library

        on.remove("O2");
        let ordovician = &palaeozoic.children[1];
        assert_eq!(tick(ordovician, &on), Tick::Part);
        assert_eq!(tick(palaeozoic, &on), Tick::Part); // and so all the way up
        assert_eq!(keys(&on), Some(vec!["A".into(), "C".into(), "O1".into()]));
        // What the sync then takes is just what is ticked.
        let wanted = keys(&on).unwrap();
        let taken = chosen_collections(&cols, &wanted).unwrap();
        assert_eq!(taken, HashSet::from(["A".into(), "C".into(), "O1".into()]));

        set_ticks(std::slice::from_ref(ordovician), &mut on, true);
        set_ticks(std::slice::from_ref(algae), &mut on, false);
        assert_eq!(tick(palaeozoic, &on), Tick::On);
        assert_eq!(keys(&on), Some(vec!["P".into()])); // those below go with it
        set_ticks(&tree, &mut on, false);
        assert!(on.is_empty());
    }

    #[test]
    fn the_collections_make_a_tree_sorted_by_name() {
        let cols = [
            json!({"key": "C", "name": "cambrian", "parentCollection": "P"}),
            json!({"key": "P", "name": "Palaeozoic", "parentCollection": false}),
            json!({"key": "O", "name": "Ordovician", "parentCollection": "P"}),
            json!({"key": "A", "name": "Algae", "parentCollection": false}),
            json!({"key": "X", "name": "Lost", "parentCollection": "GONE"}),
            json!({"key": "L1", "name": "loop", "parentCollection": "L2"}),
            json!({"key": "L2", "name": "loop", "parentCollection": "L1"}),
        ];
        let tree = collection_tree(&cols);
        let names: Vec<&str> = tree.iter().map(|n| n.name.as_str()).collect();
        assert_eq!(names, ["Algae", "Lost", "Palaeozoic"]); // the orphan at the top; the loop nowhere
        let below: Vec<&str> = tree[2].children.iter().map(|n| n.name.as_str()).collect();
        assert_eq!(below, ["cambrian", "Ordovician"]);
        assert!(tree[0].children.is_empty());
    }

    #[test]
    fn years_as_python_finds_them() {
        assert_eq!(year("March 2020"), "2020");
        assert_eq!(year("1999-05-01"), "1999");
        assert_eq!(year("ca. 1450, reprinted 1872"), "1872");
        assert_eq!(year("12020"), "");
        assert_eq!(year("2020a 1988"), "1988");
        assert_eq!(year(""), "");
        assert_eq!(year("2100"), "");
    }

    #[test]
    fn the_next_page_is_read_from_the_link_header() {
        let h = r#"<https://api.zotero.org/users/1/items?start=100>; rel="next", <https://api.zotero.org/users/1/items?start=900>; rel="last""#;
        assert_eq!(
            next_link(h).as_deref(),
            Some("https://api.zotero.org/users/1/items?start=100")
        );
        assert_eq!(next_link(r#"<https://x/last>; rel="last""#), None);
        assert_eq!(next_link(""), None);
    }

    #[test]
    fn a_pdf_is_known_by_its_first_kib() {
        assert!(looks_like_pdf(b"%PDF-1.4\n..."));
        assert!(looks_like_pdf(b"junk junk %PDF-1.7"));
        assert!(!looks_like_pdf(b"<html><body>blocked</body></html>"));
        let mut late = vec![b' '; 1030];
        late.extend_from_slice(b"%PDF-");
        assert!(!looks_like_pdf(&late));
        assert_eq!(
            not_a_pdf("X1", b"  <html>", 413),
            "X1: not a PDF (413 bytes, HTML — a web filter block page?)"
        );
    }

    fn colls() -> Vec<Value> {
        vec![
            json!({"key": "AAAA", "name": "Palaeozoic", "parentCollection": false}),
            json!({"key": "BBBB", "name": "Cambrian", "parentCollection": "AAAA"}),
            json!({"key": "CCCC", "name": "Elsewhere", "parentCollection": false}),
        ]
    }

    #[test]
    fn chosen_collections_and_those_under_them() {
        let all = chosen_collections(&colls(), &[]).unwrap();
        assert_eq!(all.len(), 3);
        let mut got: Vec<String> = chosen_collections(&colls(), &["Palaeozoic".into()])
            .unwrap()
            .into_iter()
            .collect();
        got.sort();
        assert_eq!(got, ["AAAA", "BBBB"]);
        assert_eq!(
            chosen_collections(&colls(), &["CCCC".into()])
                .unwrap()
                .len(),
            1
        );
        assert_eq!(
            chosen_collections(&colls(), &["Typo".into()]).unwrap_err(),
            "no Zotero collection 'Typo'"
        );
    }
}
