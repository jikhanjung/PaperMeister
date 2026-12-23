//! `pmsync` — PaperMeister Sync from the command line. Same commands, options, output
//! and exit codes as the Python pmsync 0.5 (server/syncclient/pmsync/cli.py).
//!
//!   login --server URL --user ID         check the ID with the server and remember both
//!   add-folder PATH --name NAME          a folder as a source
//!   add-zotero --library ID --key KEY --name NAME [--zotero-dir DIR] [--collection KEY_OR_NAME ...]
//!   sources                              list what is configured
//!   sync [--source NAME] [--dry-run] [--allow-mass-removal] [--workers N]
//!   watch [--source NAME] [--every SECONDS] [--max-new N]
//!                                        keep running and send new PDFs as they appear (adds only)
//!   status [--source NAME]               the server's counts for each source
//!
//! `-v` prints every HTTP request (to the server and to Zotero) on stderr.

use std::path::{Path, PathBuf};
use std::process::ExitCode;

use clap::{Parser, Subcommand};
use pmsync::client::{self, Server};
use pmsync::config::{self, Preferences, SourceConfig};
use pmsync::hashcache::{HashCache, path_key};
use pmsync::sync::{self, Options, SyncError};
use pmsync::watch::{Look, Watcher};
use serde_json::{Value, json};

#[derive(Parser)]
#[command(name = "pmsync", about = "PaperMeister Sync", version = pmsync::VERSION)]
struct Cli {
    #[arg(short, long)]
    verbose: bool,
    #[command(subcommand)]
    cmd: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Check the ID with the server and remember both
    Login {
        #[arg(long, default_value = config::DEFAULT_SERVER)]
        server: String,
        #[arg(long)]
        user: String,
    },
    /// Add a PDF folder as a source
    AddFolder {
        path: String,
        #[arg(long)]
        name: Option<String>,
    },
    /// Add a Zotero library as a source
    AddZotero {
        /// Zotero user library id
        #[arg(long)]
        library: String,
        /// Zotero API key
        #[arg(long)]
        key: String,
        #[arg(long, default_value = "Zotero")]
        name: String,
        /// local Zotero data folder (with storage/), to skip downloads
        #[arg(long)]
        zotero_dir: Option<String>,
        /// only this collection (key or name) and those under it; repeat for more. Default: all
        #[arg(long)]
        collection: Vec<String>,
    },
    /// List what is configured
    Sources,
    /// Send the sources to the server
    Sync {
        #[arg(long)]
        source: Option<String>,
        #[arg(long)]
        dry_run: bool,
        #[arg(long)]
        allow_mass_removal: bool,
        #[arg(long, default_value_t = 3)]
        workers: usize,
    },
    /// Keep running and send new PDFs as they appear (adds only)
    Watch {
        #[arg(long)]
        source: Option<String>,
        /// seconds between looks at a folder
        #[arg(long, default_value_t = 60)]
        every: u64,
        /// hold more new PDFs at once than this (default 100; 0: no limit)
        #[arg(long, default_value_t = 100)]
        max_new: usize,
    },
    /// The server's counts for each source
    Status {
        #[arg(long)]
        source: Option<String>,
    },
}

/// How a command ends other than well: a message and exit code 1 (Python's `SystemExit('…')`
/// or a caught error).
enum Fail {
    Exit(String),
    Client(client::Error),
}

impl From<client::Error> for Fail {
    fn from(e: client::Error) -> Self {
        Fail::Client(e)
    }
}

impl From<std::io::Error> for Fail {
    fn from(e: std::io::Error) -> Self {
        Fail::Exit(e.to_string())
    }
}

type Done = Result<u8, Fail>;

fn main() -> ExitCode {
    let cli = Cli::parse();
    pmsync::set_verbose(cli.verbose);
    let outcome = config::load()
        .map_err(Fail::from)
        .and_then(|mut prefs| run(cli.cmd, &mut prefs, cli.verbose));
    match outcome {
        Ok(code) => ExitCode::from(code),
        Err(Fail::Exit(msg)) => {
            eprintln!("{msg}");
            ExitCode::from(1)
        }
        Err(Fail::Client(e @ client::Error::Server { .. })) => {
            eprintln!("server: {e}");
            ExitCode::from(1)
        }
        Err(Fail::Client(e)) => {
            // No server at that address, a name that doesn't resolve, a timeout: one line.
            eprintln!("cannot reach the server: {e}");
            ExitCode::from(1)
        }
    }
}

fn run(cmd: Command, prefs: &mut Preferences, verbose: bool) -> Done {
    match cmd {
        Command::Login { server, user } => login(prefs, &server, &user),
        Command::AddFolder { path, name } => add_folder(prefs, &path, name),
        Command::AddZotero {
            library,
            key,
            name,
            zotero_dir,
            collection,
        } => {
            let src = SourceConfig {
                name,
                kind: "zotero".to_owned(),
                library_id: library,
                api_key: key,
                zotero_dir: zotero_dir
                    .map(|d| expand_user(&d).to_string_lossy().into_owned())
                    .unwrap_or_default(),
                collections: collection,
                ..SourceConfig::default()
            };
            add(prefs, src)
        }
        Command::Sources => {
            sources(prefs);
            Ok(0)
        }
        Command::Sync {
            source,
            dry_run,
            allow_mass_removal,
            workers,
        } => {
            let mut opts = Options {
                dry_run,
                allow_mass_removal,
                workers,
                ..Options::default()
            };
            // For the server's contract tests only: small pieces without thousands of files
            // (the Python tests patch sync.PARTIAL_ITEMS instead).
            if let Some(n) = std::env::var("PMSYNC_PARTIAL_ITEMS")
                .ok()
                .and_then(|v| v.parse().ok())
            {
                opts.partial_items = n;
            }
            sync(prefs, source.as_deref(), &opts, verbose)
        }
        Command::Watch {
            source,
            every,
            max_new,
        } => watch(prefs, source.as_deref(), every, max_new, verbose),
        Command::Status { source } => status(prefs, source.as_deref()),
    }
}

fn server(prefs: &Preferences) -> Result<Server, Fail> {
    if prefs.server.is_empty() || prefs.user_id.is_empty() {
        return Err(Fail::Exit(
            "not logged in: run `pmsync login --server URL --user ID` first".to_owned(),
        ));
    }
    Ok(Server::new(&prefs.server, &prefs.user_id))
}

fn login(prefs: &mut Preferences, url: &str, user: &str) -> Done {
    let me = Server::new(url, user).me()?;
    prefs.server = url.trim_end_matches('/').to_owned();
    prefs.user_id = me
        .get("id")
        .and_then(Value::as_str)
        .unwrap_or(user)
        .to_owned();
    config::save(prefs)?;
    println!(
        "{} on {} (server {})",
        prefs.user_id,
        prefs.server,
        text(&me["server_version"])
    );
    Ok(0)
}

fn expand_user(path: &str) -> PathBuf {
    match path.strip_prefix('~') {
        Some(rest) if rest.is_empty() || rest.starts_with(['/', '\\']) => dirs::home_dir()
            .unwrap_or_default()
            .join(rest.trim_start_matches(['/', '\\'])),
        _ => PathBuf::from(path),
    }
}

fn add(prefs: &mut Preferences, src: SourceConfig) -> Done {
    if prefs.source(&src.name).is_some() {
        return Err(Fail::Exit(format!(
            "a source named {} already exists",
            py_repr(&src.name)
        )));
    }
    println!("added {} source {}", src.kind, py_repr(&src.name));
    prefs.sources.push(src);
    config::save(prefs)?;
    Ok(0)
}

fn add_folder(prefs: &mut Preferences, path: &str, name: Option<String>) -> Done {
    let resolved = path_key(&expand_user(path));
    if !Path::new(&resolved).is_dir() {
        return Err(Fail::Exit(format!("not a folder: {resolved}")));
    }
    let name = name.unwrap_or_else(|| {
        Path::new(&resolved)
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default()
    });
    add(prefs, SourceConfig::directory(&name, &resolved))
}

fn sources(prefs: &Preferences) {
    if prefs.sources.is_empty() {
        println!("no sources");
    }
    for s in &prefs.sources {
        let place = if s.kind == "directory" {
            s.path.clone()
        } else {
            let mut w = format!("library {}", s.library_id);
            if !s.zotero_dir.is_empty() {
                w += &format!(", {}", s.zotero_dir);
            }
            if !s.collections.is_empty() {
                w += &format!(", collections {}", s.collections.join(", "));
            }
            w
        };
        let id = s
            .server_id
            .filter(|i| *i != 0)
            .map_or("-".to_owned(), |i| i.to_string());
        println!("{}\t{}\t{}\tserver id {}", s.name, s.kind, place, id);
    }
}

fn chosen(prefs: &Preferences, name: Option<&str>) -> Result<Vec<String>, Fail> {
    let names: Vec<String> = prefs
        .sources
        .iter()
        .filter(|s| name.is_none_or(|n| n == s.name))
        .map(|s| s.name.clone())
        .collect();
    if names.is_empty() {
        return Err(Fail::Exit(match name {
            Some(n) => format!("no source named {}", py_repr(n)),
            None => "no sources: add-folder or add-zotero first".to_owned(),
        }));
    }
    Ok(names)
}

fn sync(prefs: &mut Preferences, source: Option<&str>, opts: &Options, verbose: bool) -> Done {
    let server = server(prefs)?;
    let cache = HashCache::open(&config::data_dir().join("hashes.sqlite3"))
        .map_err(|e| Fail::Exit(format!("the hash cache: {e}")))?;
    let tell = |p: sync::Progress| {
        if verbose {
            eprintln!("{p:?}");
        }
    };
    let mut status = 0;
    for name in chosen(prefs, source)? {
        let src = prefs.source_mut(&name).expect("chosen from the list");
        let report = match sync::sync_source(&server, src, &cache, opts, &tell) {
            Ok(r) => r,
            Err(e) => {
                eprintln!("{name}: {e}");
                if let SyncError::Server(ce) = &e
                    && ce.code() == "mass_removal"
                {
                    eprintln!("  (re-run with --allow-mass-removal if that is really meant)");
                }
                // A source registered before the failure keeps its new id.
                config::save(prefs)?;
                status = 1;
                continue;
            }
        };
        config::save(prefs)?; // keeps the server id it was given
        if report.dry_run {
            println!(
                "{}: {} items, would upload {} (dry run)",
                report.source, report.items, report.would_upload
            );
        } else {
            let it = &report.summary["items"];
            let mut line = format!(
                "{}: {} items (+{} ~{} -{}), uploaded {} ({:.1} MB)",
                report.source,
                report.items,
                text(&it["added"]),
                text(&it["updated"]),
                text(&it["removed"]),
                report.uploaded,
                report.upload_bytes as f64 / 1e6
            );
            if !report.failed.is_empty() {
                line += &format!(", {} failed", report.failed.len());
            }
            if !report.not_pdf.is_empty() {
                line += &format!(", {} not PDFs", report.not_pdf.len());
            }
            if !report.not_local.is_empty() {
                line += &format!(", {} not available here", report.not_local.len());
            }
            println!("{line}");
        }
        for line in (report.failed.iter())
            .chain(&report.not_pdf)
            .chain(&report.skipped)
        {
            eprintln!("  {line}");
        }
        if !(report.failed.is_empty() && report.not_pdf.is_empty()) {
            status = 1;
        }
    }
    println!(
        "hash cache: {} known, {} hashed",
        cache.hits(),
        cache.misses()
    );
    Ok(status)
}

/// How many of the changes waiting for a sync are named.
const CHANGES_SHOWN: usize = 20;

/// One line for what a look at a source found; "" when there is nothing to say.
fn look_text(look: &Look) -> String {
    match look.kind {
        "sent" => {
            let r = look.report.as_ref().expect("a sent look has its report");
            let mut line = format!(
                "{} new PDFs, uploaded {} ({:.1} MB)",
                look.new,
                r.uploaded,
                r.upload_bytes as f64 / 1e6
            );
            if !r.failed.is_empty() {
                let first: Vec<&str> = r.failed.iter().take(3).map(String::as_str).collect();
                line += &format!(
                    ", {} failed (tried again later): {}",
                    r.failed.len(),
                    first.join("; ")
                );
            }
            if !r.not_pdf.is_empty() {
                line += &format!(", {} not PDFs, left out", r.not_pdf.len());
            }
            if !r.not_local.is_empty() {
                line += &format!(", {} not available here", r.not_local.len());
            }
            line
        }
        _ if !look.refused.is_empty() && look.kind != "sent" => format!(
            "{} not PDFs, left out: {}",
            look.refused.len(),
            look.refused.join(", ")
        ),
        "held" => format!(
            "{} new PDFs at once: held. Run `sync`, or `watch` with a larger --max-new (0: no limit)",
            look.new
        ),
        "unsynced" => {
            "not synced from here yet: run `sync` once, then new PDFs go by themselves".to_owned()
        }
        "away" => format!("cannot be reached, trying again: {}", look.error),
        "error" => look.error.clone(),
        _ if !look.unready.is_empty() => {
            let first: Vec<&str> = look.unready.iter().take(3).map(String::as_str).collect();
            format!(
                "{} not complete yet: {}",
                look.unready.len(),
                first.join(", ")
            )
        }
        _ if !look.changes.is_empty() => {
            let mut line = format!(
                "{} files gone, moved or edited since they were sent: run `sync` to tell the server",
                look.changes.len()
            );
            for c in look.changes.iter().take(CHANGES_SHOWN) {
                line += &format!("\n  {}: {}", c.kind, c.name);
                if !c.to.is_empty() {
                    line += &format!(" -> {}", c.to);
                }
            }
            if look.changes.len() > CHANGES_SHOWN {
                line += &format!("\n  … and {} more", look.changes.len() - CHANGES_SHOWN);
            }
            line
        }
        _ => String::new(),
    }
}

fn watch(
    prefs: &Preferences,
    source: Option<&str>,
    every: u64,
    max_new: usize,
    verbose: bool,
) -> Done {
    let server = server(prefs)?;
    let names = chosen(prefs, source)?;
    let sources: Vec<SourceConfig> = names
        .iter()
        .filter_map(|n| prefs.source(n).cloned())
        .collect();
    let max_new = if max_new == 0 { usize::MAX } else { max_new };
    let mut watcher = Watcher::new(
        config::data_dir().join("hashes.sqlite3"),
        max_new,
        every.max(5) as f64,
    );
    let heard = |source: &str, p: sync::Progress| {
        if verbose {
            eprintln!("{source}: {p:?}");
        }
    };
    if std::env::var_os("PMSYNC_WATCH_STEPS").is_some() {
        return Ok(watch_steps(watcher, &server, &sources));
    }
    println!("watching {} (Ctrl-C to stop)", names.join(", "));
    let mut said: std::collections::HashMap<String, String> = Default::default();
    loop {
        for look in watcher.tick(&server, &sources, Some(&heard)) {
            let text = look_text(&look);
            if !text.is_empty() && (look.kind == "sent" || said.get(&look.source) != Some(&text)) {
                println!("{} {}: {}", pmsync::local_stamp(), look.source, text);
            }
            said.insert(look.source, text);
        }
        std::thread::sleep(std::time::Duration::from_secs(5));
    }
}

/// The server's contract tests drive the watcher a step at a time, on a clock of their own
/// (`PMSYNC_WATCH_STEPS`; not for people). One command a line on stdin, one JSON line back:
/// `tick SECONDS` — the clock moves on, then a tick: its looks (each with its `text`);
/// `allow NAME` — yes to that source's held PDFs; `soon` — `look_soon`.
fn watch_steps(watcher: Watcher, server: &Server, sources: &[SourceConfig]) -> u8 {
    use std::io::{BufRead, Write};
    use std::sync::atomic::{AtomicU64, Ordering};
    let now = std::sync::Arc::new(AtomicU64::new(1000f64.to_bits()));
    let clock = now.clone();
    let mut watcher = watcher.with_clock(Box::new(move || {
        f64::from_bits(clock.load(Ordering::SeqCst))
    }));
    let mut out = std::io::stdout().lock();
    for line in std::io::stdin().lock().lines() {
        let Ok(line) = line else { break };
        let (cmd, arg) = line.trim().split_once(' ').unwrap_or((line.trim(), ""));
        let answer = match cmd {
            "tick" => {
                let after: f64 = arg.parse().unwrap_or(0.0);
                let t = f64::from_bits(now.load(Ordering::SeqCst)) + after;
                now.store(t.to_bits(), Ordering::SeqCst);
                let looks: Vec<Value> = watcher
                    .tick(server, sources, None)
                    .iter()
                    .map(|look| {
                        let mut v = serde_json::to_value(look).unwrap_or_default();
                        v["text"] = json!(look_text(look));
                        v
                    })
                    .collect();
                json!(looks)
            }
            "allow" => match sources.iter().find(|s| s.name == arg) {
                Some(cfg) => {
                    watcher.allow(cfg);
                    json!("ok")
                }
                None => json!(format!("no source named {arg}")),
            },
            "soon" => {
                watcher.look_soon();
                json!("ok")
            }
            other => json!(format!("unknown step {other}")),
        };
        if writeln!(out, "{answer}")
            .and_then(|()| out.flush())
            .is_err()
        {
            break;
        }
    }
    0
}

fn status(prefs: &Preferences, source: Option<&str>) -> Done {
    let server = server(prefs)?;
    for name in chosen(prefs, source)? {
        let src = prefs.source(&name).expect("chosen from the list");
        let Some(id) = src.server_id.filter(|i| *i != 0) else {
            println!("{}: not synced yet", src.name);
            continue;
        };
        let st = server.source_status(id)?;
        println!(
            "{}: {} items, {} collections, {}/{} files on the server, last sync {}",
            src.name,
            text(&st["items"]),
            text(&st["collections"]),
            text(&st["files_on_server"]),
            text(&st["files"]),
            text(&st["last_snapshot_at"])
        );
    }
    Ok(0)
}

/// A JSON value as Python's `str()` of it printed: strings bare, null as `None`.
fn text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => "None".to_owned(),
        Value::Bool(true) => "True".to_owned(),
        Value::Bool(false) => "False".to_owned(),
        other => other.to_string(),
    }
}

/// Python's `repr()` of a plain string, as the 0.5 messages quote names.
fn py_repr(s: &str) -> String {
    if s.contains('\'') && !s.contains('"') {
        format!("\"{s}\"")
    } else {
        format!("'{}'", s.replace('\\', "\\\\").replace('\'', "\\'"))
    }
}
