//! The window's state and its work, without the window (which is `pmsync-gui`, egui).
//!
//! The same behaviour as the Python pmsync 0.5 window (`pmsync/window.py`): server address and
//! user ID with [확인]; the sources with their last sync; [지금 동기화] with a progress line and
//! a log; a source the server refuses because the snapshot would remove most of it is asked
//! about afterwards, and sent again with `allow_mass_removal` only if the user says so. With
//! [새 PDF 지켜보기] on, the watcher looks at the sources and new PDFs go up by themselves;
//! what went away or changed waits for [지금 동기화].
//!
//! Syncs and the watcher's looks run one after another on an engine thread of their own, with
//! its own clock — so they go on while the window is hidden in the tray and draws nothing.
//! Login checks and updates run on short threads. All of them change the [`Model`] under its
//! lock and call `wake` (a repaint); the window only draws it and calls the methods here.

use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::Value;

use crate::client::{self, Server};
use crate::config::{self, Preferences, SourceConfig};
use crate::hashcache::{HashCache, path_key};
use crate::i18n::{self, t, tr};
use crate::problems::{self, Problem};
use crate::sync::{Options, Progress, Report, SyncError, Tell};
use crate::update::{self, Offer};
use crate::watch::{Change, Heard, Look, Watcher};
use crate::{autostart, sent};

pub const UPDATE_EVERY: Duration = Duration::from_secs(6 * 3600);
/// The watcher itself knows whose turn it is.
pub const WATCH_TICK: Duration = Duration::from_secs(15);
/// A first sync reads hundreds of files: a log line per 25, every one in the status.
const HASH_EVERY: u64 = 25;
const LOG_MOST: usize = 20_000;

// ── texts ─────────────────────────────────────────────────────────────────────────────

pub fn kind_label(kind: &str) -> String {
    match kind {
        "directory" => tr("폴더"),
        "zotero" => "Zotero".to_owned(),
        other => other.to_owned(),
    }
}

pub fn describe(src: &SourceConfig) -> String {
    describe_with(src, usize::MAX)
}

/// As `describe`, with the first few collections only: all but one of a large library is a
/// long list.
pub fn describe_short(src: &SourceConfig) -> String {
    describe_with(src, 3)
}

fn describe_with(src: &SourceConfig, most: usize) -> String {
    if src.kind == "directory" {
        return src.path.clone();
    }
    let mut where_ = format!("library {}", src.library_id);
    let shown = if src.collection_names.len() == src.collections.len() {
        &src.collection_names
    } else {
        &src.collections
    };
    if shown.len() > most {
        let names = shown[..most].join(", ");
        let more = shown.len() - most;
        where_ += &t(" · {names} 외 {n}개", &[("names", &names), ("n", &more)]);
    } else if !shown.is_empty() {
        where_ += &format!(" · {}", shown.join(", "));
    }
    where_
}

/// An ISO time from the server as `MM-DD HH:MM` here; "—" for none.
pub fn short_time(iso: Option<&str>) -> String {
    match iso.filter(|s| !s.is_empty()) {
        None => "—".to_owned(),
        Some(s) => parse_iso(s).map_or_else(|| s.to_owned(), crate::local_stamp_at),
    }
}

/// `3120` → `3,120`.
pub fn grouped(n: u64) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// How much of a line of the log is the time before it (`12-22 10:56 `); 0 when it has none.
pub fn stamp_len(line: &str) -> usize {
    let shape = b"00-00 00:00 ";
    let b = line.as_bytes();
    let same = |(x, y): (&u8, &u8)| {
        if *y == b'0' {
            x.is_ascii_digit()
        } else {
            x == y
        }
    };
    if b.len() > shape.len() && b.iter().zip(shape).all(same) {
        shape.len()
    } else {
        0
    }
}

/// `2026-12-22T10:56:01.5+09:00` (or `Z`) → seconds since 1970.
pub fn parse_iso(s: &str) -> Option<i64> {
    let (date, rest) = s.split_once(['T', ' '])?;
    let mut d = date.split('-').map(|p| p.parse::<i64>().ok());
    let (y, mo, day) = (d.next()??, d.next()??, d.next()??);
    let (time, offset) = match rest.find(['+', '-', 'Z']) {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, ""),
    };
    let mut tm = time.split(':');
    let h: i64 = tm.next()?.parse().ok()?;
    let mi: i64 = tm.next()?.parse().ok()?;
    let sec: i64 = tm.next().map_or(Some(0.0), |x| x.parse::<f64>().ok())? as i64;
    let off = match offset {
        "" | "Z" => 0,
        o => {
            let sign = if o.starts_with('-') { -1 } else { 1 };
            let (oh, om) = o[1..].split_once(':').unwrap_or((&o[1..], "0"));
            sign * (oh.parse::<i64>().ok()? * 3600 + om.parse::<i64>().ok()? * 60)
        }
    };
    // Days from 1970-01-01 (Howard Hinnant's days_from_civil).
    let y2 = if mo <= 2 { y - 1 } else { y };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let doy = (153 * (mo + if mo > 2 { -3 } else { 9 }) + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + doe - 719_468;
    Some(days * 86400 + h * 3600 + mi * 60 + sec - off)
}

fn mb(n: f64) -> String {
    let s = format!("{:.1}", n / 1e6);
    // Python's `{:,.1f}`: thousands with commas.
    let (int, frac) = s.split_once('.').unwrap_or((&s, "0"));
    let mut grouped = String::new();
    for (i, c) in int.chars().enumerate() {
        if i > 0 && (int.len() - i) % 3 == 0 {
            grouped.push(',');
        }
        grouped.push(c);
    }
    format!("{grouped}.{frac} MB")
}

fn clock(seconds: f64) -> String {
    let s = seconds as u64;
    if s >= 3600 {
        format!("{}:{:02}:{:02}", s / 3600, s / 60 % 60, s % 60)
    } else {
        format!("{}:{:02}", s / 60, s % 60)
    }
}

fn num(v: &Value) -> i64 {
    v.as_i64().unwrap_or(0)
}

/// (log line, status line) for one step of a sync; either may be "".
pub fn progress_text(name: &str, p: &Progress) -> (String, String) {
    match p {
        Progress::Scanning { place, .. } => (
            t("  읽는 중: {where}", &[("where", place)]),
            t("{name}: 읽는 중", &[("name", &name)]),
        ),
        Progress::Hashing {
            n,
            name: file,
            size,
        } => {
            let line = if *n == 1 || n % HASH_EVERY == 0 {
                t("  해시 계산 {n}개째: {file}", &[("n", n), ("file", file)])
            } else {
                String::new()
            };
            let status = t(
                "{name}: 해시 계산 {n} — {file} ({size})",
                &[
                    ("name", &name),
                    ("n", n),
                    ("file", file),
                    ("size", &mb(*size as f64)),
                ],
            );
            (line, status)
        }
        Progress::Scanned {
            items,
            files,
            hashed,
            cached,
            skipped,
        } => {
            let mut line = t(
                "  읽음: 항목 {items}, 파일 {files} (새로 해시 {hashed}, 캐시 {cached})",
                &[
                    ("items", items),
                    ("files", files),
                    ("hashed", hashed),
                    ("cached", cached),
                ],
            );
            if *skipped > 0 {
                line += &t(", 건너뜀 {n}", &[("n", skipped)]);
            }
            (line, t("{name}: 서버에 보내는 중", &[("name", &name)]))
        }
        Progress::Registered { id } => (
            t("  서버에 새 소스로 등록 (id {id})", &[("id", id)]),
            String::new(),
        ),
        Progress::Sending { done, total } => (
            String::new(),
            t(
                "{name}: 서버에 보내는 중 {done} / {total}",
                &[("name", &name), ("done", done), ("total", total)],
            ),
        ),
        Progress::Snapshot { summary, missing } => {
            let (c, it, f) = (
                &summary["collections"],
                &summary["items"],
                &summary["files"],
            );
            let line = t(
                "  서버 반영: 컬렉션 +{c_added} ~{c_updated} -{c_removed}, \
                 항목 +{i_added} ~{i_updated} -{i_removed} (그대로 {unchanged}), \
                 파일 +{f_added} -{f_removed}, 이미 서버에 있어 연결 {linked}, 서버에 없는 파일 {missing}",
                &[
                    ("c_added", &num(&c["added"])),
                    ("c_updated", &num(&c["updated"])),
                    ("c_removed", &num(&c["removed"])),
                    ("i_added", &num(&it["added"])),
                    ("i_updated", &num(&it["updated"])),
                    ("i_removed", &num(&it["removed"])),
                    ("unchanged", &num(&it["unchanged"])),
                    ("f_added", &num(&f["added"])),
                    ("f_removed", &num(&f["removed"])),
                    ("linked", &num(&f["linked"])),
                    ("missing", missing),
                ],
            );
            (line, String::new())
        }
        Progress::Uploading {
            total,
            bytes,
            duplicates,
            not_local,
        } => {
            if *total == 0 {
                return (tr("  올릴 파일 없음"), String::new());
            }
            let mut line = t(
                "  올리기 시작: {total}개, {size}",
                &[("total", total), ("size", &mb(*bytes as f64))],
            );
            if *duplicates > 0 {
                line += &t(
                    " (같은 파일이 여러 항목에 있어 한 번만: {n})",
                    &[("n", duplicates)],
                );
            }
            if *not_local > 0 {
                line += &t(", 여기에 없어 못 올림 {n}", &[("n", not_local)]);
            }
            (
                line,
                t(
                    "{name}: 올리는 중 0 / {total}",
                    &[("name", &name), ("total", total)],
                ),
            )
        }
        Progress::Fetching { name: file } => (
            t("  Zotero에서 받는 중: {file}", &[("file", file)]),
            String::new(),
        ),
        Progress::Uploaded {
            done,
            total,
            name: file,
            size,
            sent,
            elapsed,
        }
        | Progress::Failed {
            done,
            total,
            name: file,
            size,
            sent,
            elapsed,
            ..
        } => {
            let rate = if *elapsed > 0.0 {
                *sent as f64 / elapsed
            } else {
                0.0
            };
            let left = total - done;
            let mut status = t(
                "{name}: 올림 {done} / {total} · {sent} · {rate} MB/s",
                &[
                    ("name", &name),
                    ("done", done),
                    ("total", total),
                    ("sent", &mb(*sent as f64)),
                    ("rate", &format!("{:.1}", rate / 1e6)),
                ],
            );
            if left > 0 && *done > 0 {
                status += &t(
                    " · 남은 시간 약 {left}",
                    &[("left", &clock(elapsed / *done as f64 * left as f64))],
                );
            }
            let line = match p {
                Progress::Failed { error, .. } => t(
                    "  [{done}/{total}] 실패: {file}: {error}",
                    &[
                        ("done", done),
                        ("total", total),
                        ("file", file),
                        ("error", error),
                    ],
                ),
                _ => format!("  [{done}/{total}] {file} ({})", mb(*size as f64)),
            };
            (line, status)
        }
        Progress::Finished { elapsed } => (
            t("  걸린 시간 {elapsed}", &[("elapsed", &clock(*elapsed))]),
            String::new(),
        ),
    }
}

/// The log line for what a look at a source found; "" when there is nothing to say.
/// The new PDFs of a look that did go: all but those that failed, are not here, or are none.
fn went(look: &Look) -> usize {
    look.report.as_ref().map_or(0, |r| {
        look.new
            .saturating_sub(r.failed.len() + r.not_local.len() + r.not_pdf.len())
    })
}

fn first_of(all: &[String], between: &str) -> String {
    let mut out = all
        .iter()
        .take(3)
        .map(String::as_str)
        .collect::<Vec<_>>()
        .join(between);
    if all.len() > 3 {
        out += " …";
    }
    out
}

/// Why a file could not be sent, for the window's list.
pub fn problem_text(p: &Problem) -> String {
    match p.kind.as_str() {
        "html" => tr("PDF가 아니라 웹 페이지(HTML)입니다. 웹 필터의 차단 페이지일 수 있습니다."),
        "empty" => tr("빈 파일입니다."),
        "other" => tr("PDF가 아닙니다."),
        "absent" => tr("이 컴퓨터에 없습니다."),
        _ => t(
            "올리지 못했습니다. 나중에 다시 보냅니다: {error}",
            &[("error", &p.why)],
        ),
    }
}

pub fn look_text(look: &Look) -> String {
    match look.kind {
        "sent" => {
            let r = look.report.as_ref().expect("a sent look has its report");
            // What went, not what was found: files, each on its own.
            let went = went(look);
            let mut said = Vec::new();
            if went > 0 {
                said.push(t(
                    "새 PDF {n}편을 보냈습니다 ({mb} MB)",
                    &[
                        ("n", &went),
                        ("mb", &format!("{:.1}", r.upload_bytes as f64 / 1e6)),
                    ],
                ));
            }
            if !r.failed.is_empty() {
                said.push(t(
                    "{n}편은 올리지 못해 나중에 다시 보냅니다: {files}",
                    &[
                        ("n", &r.failed.len()),
                        ("files", &first_of(&r.failed, "; ")),
                    ],
                ));
            }
            if !r.not_local.is_empty() {
                said.push(t(
                    "{n}편은 이 컴퓨터에 없습니다",
                    &[("n", &r.not_local.len())],
                ));
            }
            let refused = r.not_pdf.len() + look.refused.len();
            if refused > 0 {
                said.push(t(
                    "PDF가 아닌 파일 {n}개는 보내지 않았습니다",
                    &[("n", &refused)],
                ));
            }
            said.join(". ")
        }
        _ if !look.refused.is_empty() => t(
            "PDF가 아닌 파일 {n}개는 보내지 않았습니다",
            &[("n", &look.refused.len())],
        ),
        "held" => t(
            "새 PDF {n}편이 한꺼번에 들어와 멈췄습니다. [올리기]를 누르면 올립니다.",
            &[("n", &look.new)],
        ),
        "unsynced" => tr("[지금 동기화]를 한 번 하면 그 뒤로 새 PDF를 지켜봅니다."),
        "away" => t(
            "닿지 않아 다시 시도합니다: {error}",
            &[("error", &look.error)],
        ),
        "error" => t("지켜보기 오류: {error}", &[("error", &look.error)]),
        _ if !look.unready.is_empty() => {
            let first: Vec<&str> = look.unready.iter().take(3).map(String::as_str).collect();
            t(
                "아직 다 받지 않은 것 같아 기다리는 파일 {n}개: {files}",
                &[("n", &look.unready.len()), ("files", &first.join(", "))],
            )
        }
        _ => String::new(),
    }
}

pub fn change_label(kind: &str) -> String {
    match kind {
        "gone" => tr("없어짐"),
        "moved" => tr("옮김"),
        "edited" => tr("내용 바뀜"),
        other => other.to_owned(),
    }
}

// ── the state ─────────────────────────────────────────────────────────────────────────

/// Where the login stands; drawn in the window's language when it is drawn.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Login {
    None,
    Checking,
    Missing,
    Unregistered,
    ServerError(String),
    Unreachable(String),
    Ok { user: String, version: String },
}

impl Login {
    pub fn text(&self) -> String {
        match self {
            Login::None | Login::Checking => String::new(),
            Login::Missing => tr("서버 주소와 ID를 넣어 주세요."),
            Login::Unregistered => tr("등록되지 않은 ID입니다."),
            Login::ServerError(e) => t("서버 오류: {error}", &[("error", e)]),
            Login::Unreachable(e) => t("서버에 닿지 않습니다: {error}", &[("error", e)]),
            Login::Ok { user, version } => t(
                "✓ {user} · 서버 {version}",
                &[("user", user), ("version", version)],
            ),
        }
    }
}

/// A question for the person; the window shows the first one waiting.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Ask {
    /// The server refused the sync of this source: it would remove most of it.
    MassRemoval(String),
    /// Watching starts after one sync of these.
    FirstSync(Vec<String>),
    /// Take this source off the list?
    Remove(String),
}

impl Ask {
    pub fn title(&self) -> String {
        match self {
            Ask::MassRemoval(_) => tr("많이 지우는 동기화"),
            Ask::FirstSync(_) => tr("새 PDF 지켜보기"),
            Ask::Remove(_) => tr("빼기"),
        }
    }

    pub fn text(&self) -> String {
        match self {
            Ask::MassRemoval(name) => t(
                "\"{name}\" 동기화가 서버의 항목을 절반 넘게 지우려 해서 멈췄습니다.\n\
                 폴더가 안 붙어 있거나 컬렉션 설정이 바뀐 것은 아닌지 확인하세요.\n\n정말 지울까요?",
                &[("name", name)],
            ),
            Ask::FirstSync(names) => t(
                "지켜보려면 먼저 한 번 동기화해야 합니다: {names}\n지금 할까요?",
                &[("names", &names.join(", "))],
            ),
            Ask::Remove(name) => t(
                "\"{name}\" 소스를 이 목록에서 뺄까요?\n서버에 이미 올라간 것은 그대로 남습니다.",
                &[("name", name)],
            ),
        }
    }
}

/// What the top of the window says: how things stand, in a sentence.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tone {
    /// Something to set up first.
    Setup,
    /// Under way.
    Busy,
    Good,
    /// Something waits for the person.
    Waiting,
    Trouble,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Overview {
    pub tone: Tone,
    pub head: String,
    pub detail: String,
    /// How much of an upload is done, 0–1.
    pub part: Option<f32>,
}

pub struct Model {
    pub prefs: Preferences,
    /// What is typed in the two fields.
    pub server_text: String,
    pub user_text: String,
    pub server: Option<Server>,
    pub login: Login,
    /// Source id → its last sync, as the server says.
    pub last_sync: HashMap<i64, String>,
    /// Source id → its files: on the server, and all of them.
    pub counts: HashMap<i64, (u64, u64)>,
    /// The upload under way: files done, and all of them.
    pub progress: Option<(usize, usize)>,
    /// The last sync did not go through.
    pub sync_failed: bool,
    /// Source → what keeps the watcher from it.
    pub trouble: BTreeMap<String, String>,
    /// Source → its files that could not be sent.
    pub problems: BTreeMap<String, Vec<Problem>>,
    /// The log is written here too, when set.
    log_file: Option<PathBuf>,
    pub log: Vec<String>,
    pub status: String,
    pub sync_queued: bool,
    pub syncing: bool,
    /// The watcher is looking (and maybe sending).
    pub looking: bool,
    pub updating: bool,
    pub installing: bool,
    /// Source → new PDFs waiting for a yes.
    pub held: BTreeMap<String, usize>,
    /// Source → what waits for a sync.
    pub changes: BTreeMap<String, Vec<Change>>,
    /// Source → the watcher's last line about it.
    said: HashMap<String, String>,
    refused: Vec<String>,
    pub offer: Option<Offer>,
    /// Instead of the offer's own line: the download, the wait.
    pub offer_text: String,
    pub asks: VecDeque<Ask>,
    /// The window is in the tray (an update then starts it there again).
    pub hidden: bool,
    pub autostart: bool,
    /// This copy can update itself (the installed one): the window offers [업데이트 확인].
    pub updates: bool,
    /// What [업데이트 확인] found, when it was not a new version.
    pub update_note: String,
}

impl Model {
    pub fn say(&mut self, line: impl Into<String>) {
        let line = line.into();
        self.to_file(&line);
        self.log.push(line);
        if self.log.len() > LOG_MOST {
            self.log.drain(..LOG_MOST / 10);
        }
    }

    fn to_file(&self, line: &str) {
        if let Some(path) = &self.log_file {
            write_log(path, line);
        }
    }

    /// The lists the last syncs and looks left.
    fn read_problems(&mut self) {
        let base = Server::new(&self.prefs.server, &self.prefs.user_id).base;
        self.problems = (self.prefs.sources.iter())
            .map(|s| (s.name.clone(), problems::load(&base, s.server_id)))
            .filter(|(_, list)| !list.is_empty())
            .collect();
    }

    /// The files that could not be sent, as (source, file).
    pub fn problem_rows(&self) -> Vec<(&str, &Problem)> {
        (self.problems.iter())
            .flat_map(|(name, list)| list.iter().map(move |p| (name.as_str(), p)))
            .collect()
    }

    /// What an upload's progress leaves in `progress`.
    fn heard(&mut self, p: &Progress) {
        match p {
            Progress::Scanning { .. } | Progress::Finished { .. } => self.progress = None,
            Progress::Uploading { total, .. } => {
                self.progress = (*total > 0).then_some((0, *total));
            }
            Progress::Uploaded { done, total, .. } | Progress::Failed { done, total, .. } => {
                self.progress = Some((*done, *total));
            }
            _ => {}
        }
    }

    pub fn busy(&self) -> bool {
        self.syncing || self.sync_queued || self.looking
    }

    /// Why [지금 동기화] is off, when it is for something the user has to do first.
    pub fn sync_blocked(&self) -> Option<String> {
        if self.server.is_none() {
            Some(tr("먼저 서버 주소와 ID를 넣고 [확인]을 누르세요."))
        } else if self.prefs.sources.is_empty() {
            Some(tr("먼저 폴더나 Zotero 라이브러리를 추가하세요."))
        } else {
            None
        }
    }

    pub fn can_sync(&self) -> bool {
        self.server.is_some()
            && !self.prefs.sources.is_empty()
            && !self.syncing
            && !self.sync_queued
    }

    /// Neither checked nor failed yet, with an address and an ID to try.
    fn connecting(&self) -> bool {
        match self.login {
            Login::Checking => true,
            Login::None => {
                self.server.is_none()
                    && !self.prefs.server.is_empty()
                    && !self.prefs.user_id.is_empty()
            }
            _ => false,
        }
    }

    /// The latest of these sources' last syncs.
    fn last_of_all(&self) -> Option<i64> {
        let ids = self.prefs.sources.iter().filter_map(|s| s.server_id);
        ids.filter_map(|id| parse_iso(self.last_sync.get(&id)?))
            .max()
    }

    pub fn overview(&self) -> Overview {
        let say = |tone, head: String, detail: String| Overview {
            tone,
            head,
            detail,
            part: None,
        };
        if self.connecting() {
            return say(Tone::Busy, tr("서버에 연결하는 중"), String::new());
        }
        if let Some((done, total)) = self.progress {
            return Overview {
                tone: Tone::Busy,
                head: t(
                    "올리는 중 {done} / {total}",
                    &[("done", &done), ("total", &total)],
                ),
                detail: self.status.clone(),
                part: Some(done as f32 / total.max(1) as f32),
            };
        }
        if self.syncing || self.sync_queued {
            return say(Tone::Busy, tr("동기화하는 중"), self.status.clone());
        }
        match &self.login {
            Login::Unregistered => {
                return say(
                    Tone::Trouble,
                    tr("등록되지 않은 ID입니다"),
                    tr("ID를 다시 확인하거나, 서버 관리자에게 등록을 부탁하세요."),
                );
            }
            Login::ServerError(e) => {
                return say(Tone::Trouble, tr("서버에 오류가 있습니다"), e.clone());
            }
            Login::Unreachable(e) => {
                return say(
                    Tone::Trouble,
                    tr("서버에 닿지 않습니다"),
                    t(
                        "네트워크와 서버 주소를 확인하세요. ({error})",
                        &[("error", e)],
                    ),
                );
            }
            _ => {}
        }
        if self.server.is_none() {
            return say(
                Tone::Setup,
                tr("서버에 연결하세요"),
                tr("서버 주소와 ID를 넣으면 PDF를 보낼 수 있습니다."),
            );
        }
        if self.prefs.sources.is_empty() {
            return say(
                Tone::Setup,
                tr("보낼 곳을 추가하세요"),
                tr("PDF 폴더나 Zotero 라이브러리를 추가하면 서버로 보냅니다."),
            );
        }
        if self.sync_failed {
            return say(
                Tone::Trouble,
                tr("동기화를 다 마치지 못했습니다"),
                tr("아래 기록에서 까닭을 보고 [지금 동기화]를 다시 누르세요."),
            );
        }
        if let Some((name, why)) = self.trouble.iter().next() {
            return say(
                Tone::Trouble,
                t("지켜보지 못하는 소스: {name}", &[("name", name)]),
                why.clone(),
            );
        }
        let changes = self.change_rows().len();
        if changes > 0 {
            return say(
                Tone::Waiting,
                t("변경 {n}개가 기다립니다", &[("n", &changes)]),
                tr("[지금 동기화]를 누르면 서버에 반영합니다."),
            );
        }
        let held = self.held_total();
        if held > 0 {
            return say(
                Tone::Waiting,
                t("새 PDF {n}편이 기다립니다", &[("n", &held)]),
                tr("한꺼번에 많이 들어와서 올리기 전에 여쭙니다."),
            );
        }
        let known = |s: &SourceConfig| {
            s.server_id
                .is_some_and(|id| self.last_sync.get(&id).is_none_or(|at| !at.is_empty()))
        };
        let fresh = self.prefs.sources.iter().filter(|s| !known(s)).count();
        if fresh > 0 {
            return say(
                Tone::Waiting,
                t("아직 보내지 않은 소스가 {n}개 있습니다", &[("n", &fresh)]),
                tr("[지금 동기화]를 누르면 처음으로 보냅니다."),
            );
        }
        let bad = self.problem_rows().len();
        if bad > 0 {
            return say(
                Tone::Waiting,
                t("보내지 못한 파일이 {n}개 있습니다", &[("n", &bad)]),
                tr("아래 [목록 보기]에서 파일과 까닭을 볼 수 있습니다."),
            );
        }
        let last = self.last_of_all().map(crate::local_stamp_at);
        let absent: u64 = (self.prefs.sources.iter())
            .filter_map(|s| self.counts.get(&s.server_id?))
            .map(|(there, all)| all.saturating_sub(*there))
            .sum();
        let absent = (absent > 0).then(|| {
            t(
                "PDF {n}개는 아직 서버에 없습니다. 이 컴퓨터나 Zotero에서 찾지 못한 파일일 수 있습니다.",
                &[("n", &absent)],
            )
        });
        let last_line = last
            .as_ref()
            .map(|at| t("마지막 동기화 {time}", &[("time", at)]));
        // Not watching, it cannot know what came since: it says when, not "all up to date".
        let (head, rest) = match (self.prefs.watch, last_line) {
            (true, last) if absent.is_none() => (tr("모두 최신입니다"), last),
            (true, last) => (tr("새 PDF를 지켜보고 있습니다"), last),
            (false, Some(last)) => (
                last,
                Some(tr("그 뒤에 넣은 PDF는 [지금 동기화]를 눌러야 올라갑니다.")),
            ),
            (false, None) => (tr("연결되었습니다"), None),
        };
        let detail = absent.or(rest).unwrap_or_default();
        say(Tone::Good, head, detail)
    }

    pub fn offer_line(&self) -> String {
        match &self.offer {
            None => String::new(),
            Some(_) if !self.offer_text.is_empty() => self.offer_text.clone(),
            Some(o) => t(
                "새 버전 {version}이 있습니다 (지금 {now}).",
                &[("version", &o.version), ("now", &crate::VERSION)],
            ),
        }
    }

    /// Changes waiting for a sync, as (source, change), in the list's order.
    pub fn change_rows(&self) -> Vec<(&str, &Change)> {
        self.changes
            .iter()
            .flat_map(|(name, list)| list.iter().map(move |c| (name.as_str(), c)))
            .collect()
    }

    pub fn held_total(&self) -> usize {
        self.held.values().sum()
    }
}

/// How many files that are no PDF the window's log names.
const NAMED: usize = 20;

/// A line at the end of the log file, with its time. Two files of at most 1 MB are kept.
fn write_log(path: &Path, line: &str) {
    if std::fs::metadata(path).is_ok_and(|m| m.len() > 1_000_000) {
        let _ = std::fs::rename(path, path.with_extension("old.log"));
    }
    let file = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path);
    if let Ok(mut f) = file {
        // (The watcher's lines have their time already.)
        let _ = if stamp_len(line) > 0 {
            writeln!(f, "{line}")
        } else {
            writeln!(f, "{} {line}", crate::local_stamp())
        };
    }
}

// ── the work ──────────────────────────────────────────────────────────────────────────

/// What the watcher does for the engine (`Watcher`; tests give a fake).
pub trait Ticker: Send {
    fn tick(
        &mut self,
        server: &Server,
        sources: &[SourceConfig],
        heard: Option<Heard<'_>>,
    ) -> Vec<Look>;
    fn look_soon(&mut self);
    fn allow(&mut self, cfg: &SourceConfig);
}

impl Ticker for Watcher {
    fn tick(
        &mut self,
        server: &Server,
        sources: &[SourceConfig],
        heard: Option<Heard<'_>>,
    ) -> Vec<Look> {
        Watcher::tick(self, server, sources, heard)
    }
    fn look_soon(&mut self) {
        Watcher::look_soon(self)
    }
    fn allow(&mut self, cfg: &SourceConfig) {
        Watcher::allow(self, cfg)
    }
}

pub type SyncFn = Arc<
    dyn Fn(&Server, &mut SourceConfig, &HashCache, &Options, Tell<'_>) -> Result<Report, SyncError>
        + Send
        + Sync,
>;

/// Starts the installer of an update (`update::install`).
pub type InstallFn = Box<dyn Fn(&Path, bool) -> io::Result<()> + Send + Sync>;

/// What the app needs from around it.
pub struct Hooks {
    pub sync: SyncFn,
    /// A message from the tray icon.
    pub notify: Box<dyn Fn(&str) + Send + Sync>,
    /// Something changed: draw again.
    pub wake: Box<dyn Fn() + Send + Sync>,
    /// Start the installer (`update::install`).
    pub install: InstallFn,
    /// End the program (the installer is replacing it).
    pub quit: Box<dyn Fn() + Send + Sync>,
    /// This program can update itself (the installed one).
    pub updates: bool,
}

impl Hooks {
    /// The real ones, save the window's own (`notify`, `wake`, `quit`).
    pub fn new(
        notify: Box<dyn Fn(&str) + Send + Sync>,
        wake: Box<dyn Fn() + Send + Sync>,
        quit: Box<dyn Fn() + Send + Sync>,
    ) -> Self {
        Self {
            sync: Arc::new(crate::sync::sync_source),
            notify,
            wake,
            install: Box::new(update::install),
            quit,
            updates: update::supported(),
        }
    }
}

enum Command {
    Sync {
        only: Option<Vec<String>>,
        allow: HashSet<String>,
    },
    Tick,
    LookSoon,
    Allow(Box<SourceConfig>),
}

#[derive(Clone)]
pub struct App {
    model: Arc<Mutex<Model>>,
    hooks: Arc<Hooks>,
    tx: Sender<Command>,
}

impl App {
    /// The app, its settings read, its engine started. `background`: the start with Windows —
    /// no login check yet (maybe no network yet); the watcher tries by itself.
    pub fn start(hooks: Hooks, ticker: Box<dyn Ticker>, background: bool) -> App {
        let prefs = config::load().unwrap_or_default();
        let lang = if prefs.language.is_empty() {
            i18n::system_language()
        } else {
            &prefs.language
        };
        i18n::set_language(lang);
        let server_text = if prefs.server.is_empty() {
            config::DEFAULT_SERVER.to_owned()
        } else {
            prefs.server.clone()
        };
        let mut model = Model {
            server_text,
            user_text: prefs.user_id.clone(),
            prefs,
            server: None,
            login: Login::None,
            last_sync: HashMap::new(),
            counts: HashMap::new(),
            progress: None,
            sync_failed: false,
            trouble: BTreeMap::new(),
            problems: BTreeMap::new(),
            log_file: None,
            log: Vec::new(),
            status: String::new(),
            sync_queued: false,
            syncing: false,
            looking: false,
            updating: false,
            installing: false,
            held: BTreeMap::new(),
            changes: BTreeMap::new(),
            said: HashMap::new(),
            refused: Vec::new(),
            offer: None,
            offer_text: String::new(),
            asks: VecDeque::new(),
            hidden: background,
            autostart: autostart::available() && autostart::enabled(),
            updates: hooks.updates,
            update_note: String::new(),
        };
        let (tx, rx) = mpsc::channel();
        model.read_problems();
        let app = App {
            model: Arc::new(Mutex::new(model)),
            hooks: Arc::new(hooks),
            tx,
        };
        let engine = app.clone();
        std::thread::Builder::new()
            .name("pmsync engine".into())
            .spawn(move || engine.engine(rx, ticker))
            .expect("a thread");
        let (logged_in, watch) = {
            let m = app.model();
            (
                !m.prefs.server.is_empty() && !m.prefs.user_id.is_empty(),
                m.prefs.watch,
            )
        };
        if logged_in && !background {
            app.check_login();
        }
        if watch {
            app.send(Command::Tick);
        }
        app
    }

    pub fn model(&self) -> MutexGuard<'_, Model> {
        self.model.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Change the model, then draw.
    fn with<R>(&self, f: impl FnOnce(&mut Model) -> R) -> R {
        let out = f(&mut self.model());
        (self.hooks.wake)();
        out
    }

    fn say(&self, line: impl Into<String>) {
        self.with(|m| m.say(line));
    }

    fn send(&self, cmd: Command) {
        let _ = self.tx.send(cmd);
    }

    fn save(m: &Model) {
        if let Err(e) = config::save(&m.prefs) {
            eprintln!("could not save the settings: {e}");
        }
    }

    /// Keep the log in `dir` too (`pmsync.log`), to look at afterwards.
    pub fn keep_log(&self, dir: &Path) {
        if std::fs::create_dir_all(dir).is_ok() {
            self.with(|m| m.log_file = Some(dir.join("pmsync.log")));
        }
    }

    // ── login ──
    /// Ask the server whether the typed ID is registered (on a thread of its own).
    pub fn check_login(&self) {
        let (url, user) = {
            let m = self.model();
            (
                m.server_text.trim().trim_end_matches('/').to_owned(),
                m.user_text.trim().to_owned(),
            )
        };
        if url.is_empty() || user.is_empty() {
            self.with(|m| m.login = Login::Missing);
            return;
        }
        self.with(|m| m.login = Login::Checking);
        let app = self.clone();
        std::thread::spawn(move || {
            let server = Server::new(&url, &user);
            match server.me() {
                Ok(me) => {
                    let id = me
                        .get("id")
                        .and_then(Value::as_str)
                        .unwrap_or(&user)
                        .to_owned();
                    let version = match &me["server_version"] {
                        Value::String(s) => s.clone(),
                        other => other.to_string(),
                    };
                    app.with(|m| {
                        m.server = Some(server);
                        m.prefs.server = url;
                        m.prefs.user_id = id.clone();
                        Self::save(m);
                        m.login = Login::Ok { user: id, version };
                    });
                    app.refresh_last_sync();
                    app.check_update();
                }
                Err(e) => {
                    let login = match &e {
                        client::Error::Server { status: 401, .. } => Login::Unregistered,
                        client::Error::Server { .. } => Login::ServerError(e.to_string()),
                        // Python showed the exception's name only.
                        other => Login::Unreachable(
                            other.to_string().split(':').next().unwrap_or("").to_owned(),
                        ),
                    };
                    app.with(|m| {
                        m.server = None;
                        m.login = login;
                    });
                }
            }
        });
    }

    fn refresh_last_sync(&self) {
        let Some(server) = self.model().server.clone() else {
            return;
        };
        let Ok(Value::Array(list)) = server.sources() else {
            return;
        };
        let last: HashMap<i64, String> = list
            .iter()
            .filter_map(|s| {
                let id = s.get("id")?.as_i64()?;
                Some((
                    id,
                    s.get("last_snapshot_at")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_owned(),
                ))
            })
            .collect();
        // Each source's files, for its row; without them the row just does not say.
        let mine: Vec<i64> = {
            let m = self.model();
            m.prefs.sources.iter().filter_map(|s| s.server_id).collect()
        };
        self.with(|m| m.last_sync = last);
        for id in mine {
            let Ok(st) = server.source_status(id) else {
                continue;
            };
            if let (Some(there), Some(all)) = (st["files_on_server"].as_u64(), st["files"].as_u64())
            {
                self.with(|m| m.counts.insert(id, (there, all)));
            }
        }
    }

    // ── sources ──
    /// Add a source; Err with the text to show when its name is taken.
    pub fn add_source(&self, src: SourceConfig) -> Result<(), String> {
        self.with(|m| {
            if m.prefs.source(&src.name).is_some() {
                return Err(t(
                    "\"{name}\" 이름의 소스가 이미 있습니다.",
                    &[("name", &src.name)],
                ));
            }
            m.prefs.sources.push(src);
            Self::save(m);
            Ok(())
        })?;
        self.send(Command::LookSoon);
        Ok(())
    }

    pub fn add_folder(&self, path: &str, name: &str) -> Result<(), String> {
        let full = path_key(Path::new(path));
        let name = if name.trim().is_empty() {
            Path::new(&full)
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_default()
        } else {
            name.trim().to_owned()
        };
        self.add_source(SourceConfig::directory(&name, &full))
    }

    pub fn ask_remove(&self, name: &str) {
        self.with(|m| m.asks.push_back(Ask::Remove(name.to_owned())));
    }

    fn remove(&self, name: &str) {
        self.with(|m| {
            m.prefs.sources.retain(|s| s.name != name);
            m.changes.remove(name);
            m.held.remove(name);
            m.trouble.remove(name);
            m.problems.remove(name);
            Self::save(m);
        });
    }

    /// The person's answer to the first question waiting.
    pub fn answer(&self, yes: bool) {
        let Some(ask) = self.with(|m| m.asks.pop_front()) else {
            return;
        };
        match ask {
            Ask::Remove(name) if yes => self.remove(&name),
            Ask::MassRemoval(name) if yes => {
                self.start_sync(Some(vec![name.clone()]), HashSet::from([name]));
            }
            Ask::FirstSync(names) if yes => self.start_sync(Some(names), HashSet::new()),
            Ask::FirstSync(_) => self.send(Command::Tick),
            _ => {}
        }
    }

    // ── sync ──
    pub fn start_sync(&self, only: Option<Vec<String>>, allow: HashSet<String>) {
        let go = self.with(|m| {
            if m.server.is_none() || m.syncing || m.sync_queued {
                return false;
            }
            m.sync_queued = true;
            if m.looking {
                // One at a time: it goes when the watcher is done.
                m.status = tr("지켜보기가 올리는 중 — 끝나면 동기화합니다");
            }
            true
        });
        if go {
            self.send(Command::Sync { only, allow });
        }
    }

    fn run_sync(&self, ticker: &mut dyn Ticker, only: Option<Vec<String>>, allow: HashSet<String>) {
        let Some((server, sources)) = self.with(|m| {
            m.sync_queued = false;
            let server = m.server.clone()?;
            let sources: Vec<SourceConfig> = m
                .prefs
                .sources
                .iter()
                .filter(|s| only.as_ref().is_none_or(|o| o.contains(&s.name)))
                .cloned()
                .collect();
            m.syncing = true;
            m.refused.clear();
            m.say(t("동기화 시작 {time}", &[("time", &crate::local_clock())]));
            Some((server, sources))
        }) else {
            return;
        };
        let mut ok = true;
        match HashCache::open(&config::data_dir().join("hashes.sqlite3")) {
            Err(e) => {
                self.say(t("  실패: {error}", &[("error", &e)]));
                ok = false;
            }
            Ok(cache) => {
                for mut src in sources {
                    let allowed = allow.contains(&src.name);
                    ok &= self.sync_one(&server, &mut src, &cache, allowed);
                }
            }
        }
        // Finished.
        self.with(|m| {
            m.syncing = false;
            m.progress = None;
            m.sync_failed = !ok;
            m.trouble.clear();
            m.read_problems();
            Self::save(m); // server ids given during the sync
            m.status = if ok {
                tr("끝")
            } else {
                tr("끝 — 로그를 보세요")
            };
            m.said.clear();
            m.held.clear();
        });
        self.refresh_last_sync();
        ticker.look_soon();
        let refused = self.with(|m| std::mem::take(&mut m.refused));
        if self.model().prefs.watch {
            self.run_tick(ticker); // the list of changes: what is left of it
        }
        self.with(|m| m.asks.extend(refused.into_iter().map(Ask::MassRemoval)));
    }

    /// One source; true when it went through.
    fn sync_one(
        &self,
        server: &Server,
        src: &mut SourceConfig,
        cache: &HashCache,
        allow: bool,
    ) -> bool {
        let name = src.name.clone();
        self.say(format!("— {name}"));
        let opts = Options {
            allow_mass_removal: allow,
            ..Options::default()
        };
        let tell = |p: Progress| {
            let (line, status) = progress_text(&name, &p);
            self.with(|m| {
                m.heard(&p);
                if !line.is_empty() {
                    m.say(line);
                }
                if !status.is_empty() {
                    m.status = status;
                }
            });
        };
        let result = (self.hooks.sync)(server, src, cache, &opts, &tell);
        // The server id it was given.
        self.with(|m| {
            if let Some(cfg) = m.prefs.source_mut(&name) {
                cfg.server_id = src.server_id;
            }
        });
        match result {
            Err(SyncError::Server(e)) if e.code() == "mass_removal" => {
                let body = match &e {
                    client::Error::Server { body, .. } => body.clone(),
                    _ => Value::Null,
                };
                self.with(|m| {
                    m.refused.push(name.clone());
                    m.say(t(
                        "  멈춤: 항목 {live}개 중 {removing}개를 지우는 동기화",
                        &[
                            ("live", &num(&body["live"])),
                            ("removing", &num(&body["removing"])),
                        ],
                    ));
                });
                false
            }
            Err(SyncError::Server(e @ client::Error::Server { .. })) => {
                self.say(format!("  {}", t("서버 오류: {error}", &[("error", &e)])));
                false
            }
            Err(e) => {
                self.say(t("  실패: {error}", &[("error", &e)]));
                false
            }
            Ok(r) => {
                let it = &r.summary["items"];
                let mut line = t(
                    "  항목 {items} (+{added} ~{updated} -{removed}), 올림 {uploaded} ({mb} MB)",
                    &[
                        ("items", &r.items),
                        ("added", &num(&it["added"])),
                        ("updated", &num(&it["updated"])),
                        ("removed", &num(&it["removed"])),
                        ("uploaded", &r.uploaded),
                        ("mb", &format!("{:.1}", r.upload_bytes as f64 / 1e6)),
                    ],
                );
                if !r.failed.is_empty() {
                    line += &t(", 실패 {n}", &[("n", &r.failed.len())]);
                }
                if !r.not_local.is_empty() {
                    line += &t(", 여기에 없음 {n}", &[("n", &r.not_local.len())]);
                }
                if !r.not_pdf.is_empty() {
                    line += &t(", PDF가 아님 {n}", &[("n", &r.not_pdf.len())]);
                }
                self.with(|m| {
                    m.say(line);
                    // The window's log names the first; its list, and the log file, all.
                    let bad: Vec<String> = (r.problems.iter())
                        .filter(|p| p.stays())
                        .map(|p| format!("    {}: {}", p.name, problem_text(p)))
                        .collect();
                    for (i, line) in bad.iter().enumerate() {
                        if i < NAMED {
                            m.say(line.clone());
                        } else {
                            m.to_file(line);
                        }
                    }
                    if bad.len() > NAMED {
                        let more = t(
                            "    외 {n}개. 전체는 [목록 보기]에 있습니다.",
                            &[("n", &(bad.len() - NAMED))],
                        );
                        m.log.push(more);
                    }
                    for f in r.failed.iter().chain(&r.skipped) {
                        m.say(format!("    {f}"));
                    }
                });
                r.failed.is_empty()
            }
        }
    }

    pub fn set_language(&self, code: &str) {
        self.with(|m| {
            if code == i18n::language() || m.busy() || m.updating {
                return;
            }
            m.prefs.language = code.to_owned();
            Self::save(m);
            i18n::set_language(code);
        });
    }

    // ── watching ──
    pub fn set_watch(&self, on: bool) {
        let fresh = self.with(|m| {
            m.prefs.watch = on;
            Self::save(m);
            if !on {
                // Not looked after any more: it would go stale.
                m.changes.clear();
                m.held.clear();
                m.trouble.clear();
                return None;
            }
            m.said.clear();
            let base = Server::new(&m.prefs.server, &m.prefs.user_id).base;
            let fresh: Vec<String> = m
                .prefs
                .sources
                .iter()
                .filter(|s| sent::load(&base, s.server_id).is_none())
                .map(|s| s.name.clone())
                .collect();
            if m.server.is_some() && !fresh.is_empty() && !m.syncing && !m.sync_queued {
                m.asks.push_back(Ask::FirstSync(fresh));
                return Some(true);
            }
            Some(false)
        });
        match fresh {
            None => {}
            Some(asked) => {
                self.send(Command::LookSoon);
                if !asked {
                    self.send(Command::Tick);
                }
            }
        }
    }

    pub fn set_autostart(&self, on: bool) {
        if let Err(e) = autostart::set_enabled(on) {
            self.say(t(
                "자동 시작을 바꾸지 못했습니다: {error}",
                &[("error", &e)],
            ));
        }
        let watch = self.with(|m| {
            m.autostart = autostart::enabled();
            m.prefs.watch
        });
        if on && !watch {
            self.set_watch(true);
        }
    }

    pub fn allow_held(&self) {
        let held: Vec<SourceConfig> = self.with(|m| {
            let list = m
                .prefs
                .sources
                .iter()
                .filter(|s| m.held.contains_key(&s.name))
                .cloned()
                .collect();
            m.held.clear();
            list
        });
        for src in held {
            self.send(Command::Allow(Box::new(src)));
        }
        self.send(Command::Tick);
    }

    fn run_tick(&self, ticker: &mut dyn Ticker) {
        let Some((server, sources)) = self.with(|m| {
            let ready = m.prefs.watch
                && !m.syncing
                && !m.installing
                && !m.prefs.server.is_empty()
                && !m.prefs.user_id.is_empty()
                && !m.prefs.sources.is_empty();
            if !ready {
                return None;
            }
            m.looking = true;
            let server = m
                .server
                .clone()
                .unwrap_or_else(|| Server::new(&m.prefs.server, &m.prefs.user_id));
            Some((server, m.prefs.sources.clone()))
        }) else {
            return;
        };
        let heard = |name: &str, p: Progress| {
            let status = progress_text(name, &p).1;
            self.with(|m| {
                m.heard(&p);
                if !status.is_empty() {
                    m.status = status;
                }
            });
        };
        let looks = ticker.tick(&server, &sources, Some(&heard));
        self.looked(looks);
    }

    fn looked(&self, looks: Vec<Look>) {
        let mut tell = Vec::new();
        let login = self.with(|m| {
            m.looking = false;
            m.progress = None;
            let (mut sent, mut refused) = (0usize, 0usize);
            let knew: usize = m.changes.values().map(Vec::len).sum();
            for look in &looks {
                let text = look_text(look);
                if !text.is_empty() && (look.kind == "sent" || m.said.get(&look.source) != Some(&text)) {
                    m.say(format!("{} {}: {}", crate::local_stamp(), look.source, text));
                }
                m.said.insert(look.source.clone(), text.clone());
                refused += look.refused.len() + look.report.as_ref().map_or(0, |r| r.not_pdf.len());
                if look.kind == "sent" {
                    sent += went(look);
                    m.status = tr("지켜보는 중");
                }
                if look.kind == "held" && !m.held.contains_key(&look.source) {
                    tell.push(format!("{}: {}", look.source, text));
                }
                if look.kind == "held" {
                    m.held.insert(look.source.clone(), look.new);
                } else {
                    m.held.remove(&look.source);
                }
                if matches!(look.kind, "away" | "error") {
                    m.trouble.insert(look.source.clone(), text.clone());
                } else {
                    // (Out of reach: keep what was known.)
                    m.trouble.remove(&look.source);
                    m.changes.insert(look.source.clone(), look.changes.clone());
                }
            }
            let n: usize = m.changes.values().map(Vec::len).sum();
            if n > 0 && knew == 0 {
                tell.push(t(
                    "없어지거나 바뀐 파일이 {n}개 있습니다. [지금 동기화]를 누르면 서버에 반영합니다.",
                    &[("n", &n)],
                ));
            }
            if sent > 0 {
                tell.push(t("새 PDF {n}편을 올렸습니다.", &[("n", &sent)]));
            }
            if refused > 0 {
                tell.push(t(
                    "PDF가 아닌 파일 {n}개는 보내지 않았습니다. 창에서 목록을 볼 수 있습니다.",
                    &[("n", &refused)],
                ));
            }
            m.read_problems();
            // The server answers: fill in the login line and the last syncs.
            m.server.is_none() && looks.iter().any(|l| matches!(l.kind, "quiet" | "waiting" | "sent" | "held"))
        });
        for text in tell {
            (self.hooks.notify)(&text);
        }
        if login {
            self.check_login();
        }
    }

    // ── its own update ──
    /// Ask the server for a newer version (on a thread of its own).
    pub fn check_update(&self) {
        self.look_for_update(false);
    }

    /// [업데이트 확인]: the same question now, and the answer said even when it is "none".
    pub fn check_update_by_hand(&self) {
        self.look_for_update(true);
    }

    fn look_for_update(&self, by_hand: bool) {
        if !self.hooks.updates {
            return;
        }
        let Some(server) = self.with(|m| {
            if m.updating {
                return None;
            }
            let s = m.server.clone()?;
            m.updating = true;
            if by_hand {
                m.update_note = tr("업데이트 확인 중…");
            }
            Some(s)
        }) else {
            return;
        };
        let app = self.clone();
        std::thread::spawn(move || {
            let answer = update::look(&server, crate::VERSION);
            let tell = app.with(|m| {
                m.updating = false;
                // Unasked, no answer is no trouble: it asks again later.
                let found = match answer {
                    Ok(found) => found,
                    Err(e) => {
                        if by_hand {
                            m.update_note =
                                t("업데이트를 확인하지 못했습니다: {error}", &[("error", &e)]);
                        }
                        return None;
                    }
                };
                if by_hand {
                    m.update_note = match &found {
                        Some(_) => String::new(),
                        None => t(
                            "최신 버전입니다 ({version}).",
                            &[("version", &crate::VERSION)],
                        ),
                    };
                }
                let found = found?;
                let new = m.offer.as_ref().is_none_or(|o| o.version != found.version);
                let text = t(
                    "새 버전 {version}이 있습니다. 창에서 [업데이트]를 누르면 설치합니다.",
                    &[("version", &found.version)],
                );
                m.offer = Some(found);
                // Asked at the window: the answer is there, not in the tray.
                (new && !by_hand).then_some(text)
            });
            if let Some(text) = tell {
                (app.hooks.notify)(&text);
            }
        });
    }

    /// Download the offered version and install it once no upload is under way.
    pub fn start_update(&self) {
        let Some((server, offer)) = self.with(|m| {
            if m.updating {
                return None;
            }
            let pair = (m.server.clone()?, m.offer.clone()?);
            m.updating = true;
            m.offer_text = t("새 버전을 받는 중 {n}%", &[("n", &0)]);
            Some(pair)
        }) else {
            return;
        };
        let app = self.clone();
        std::thread::spawn(move || {
            let got = update::fetch(&server, &offer, |n| {
                app.with(|m| m.offer_text = t("새 버전을 받는 중 {n}%", &[("n", &n)]));
            });
            let path = match got {
                Ok(p) => p,
                Err(e) => {
                    app.with(|m| {
                        m.updating = false;
                        m.offer_text.clear();
                        m.say(t("업데이트를 받지 못했습니다: {error}", &[("error", &e)]));
                    });
                    return;
                }
            };
            // Never in the middle of an upload.
            let background = loop {
                let ready = app.with(|m| {
                    if m.busy() {
                        m.offer_text = tr("올리기가 끝나면 설치합니다");
                        None
                    } else {
                        m.installing = true;
                        Some(m.hidden)
                    }
                });
                if let Some(bg) = ready {
                    break bg;
                }
                std::thread::sleep(Duration::from_secs(1));
            };
            match (app.hooks.install)(&path, background) {
                Ok(()) => (app.hooks.quit)(), // the installer replaces the files and starts us again
                Err(e) => app.with(|m| {
                    m.installing = false;
                    m.updating = false;
                    m.offer_text.clear();
                    m.say(t("설치를 시작하지 못했습니다: {error}", &[("error", &e)]));
                }),
            }
        });
    }

    // ── the engine ──
    fn engine(self, rx: Receiver<Command>, mut ticker: Box<dyn Ticker>) {
        let (mut last_tick, mut next_update) = (Instant::now(), Instant::now() + UPDATE_EVERY);
        loop {
            let wait = WATCH_TICK.saturating_sub(last_tick.elapsed());
            match rx.recv_timeout(wait) {
                Err(RecvTimeoutError::Disconnected) => return,
                Err(RecvTimeoutError::Timeout) | Ok(Command::Tick) => {
                    last_tick = Instant::now();
                    self.run_tick(ticker.as_mut());
                }
                Ok(Command::Sync { only, allow }) => self.run_sync(ticker.as_mut(), only, allow),
                Ok(Command::LookSoon) => ticker.look_soon(),
                Ok(Command::Allow(cfg)) => ticker.allow(&cfg),
            }
            if last_tick.elapsed() >= WATCH_TICK {
                last_tick = Instant::now();
                self.run_tick(ticker.as_mut());
            }
            if Instant::now() >= next_update {
                next_update = Instant::now() + UPDATE_EVERY;
                self.check_update();
            }
        }
    }
}

#[cfg(test)]
mod tests;
