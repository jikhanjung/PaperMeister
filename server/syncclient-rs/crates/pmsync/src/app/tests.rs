//! The window's logic, as tests/test_pmsync_window.py tries the Python one: a stub server on
//! a local port, a sync function and a watcher of the test's own.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Receiver;

use serde_json::json;
use sha2::{Digest, Sha256};

use super::*;
use crate::watch::Change;

/// What the stub server answers: (method, path, user) → (status, body).
type Route = Box<dyn Fn(&str, &str, &str) -> (u16, Vec<u8>) + Send + Sync>;

/// A server on a local port; its URL.
fn stub(route: Route) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/PaperMeister", listener.local_addr().unwrap());
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let mut reader = BufReader::new(stream.try_clone().unwrap());
            let mut first = String::new();
            if reader.read_line(&mut first).is_err() {
                continue;
            }
            let (mut user, mut length) = (String::new(), 0usize);
            loop {
                let mut line = String::new();
                if reader.read_line(&mut line).unwrap_or(0) == 0 || line == "\r\n" {
                    break;
                }
                let (k, v) = line.split_once(':').unwrap_or(("", ""));
                match k.to_ascii_lowercase().as_str() {
                    "x-pm-user" => user = v.trim().to_owned(),
                    "content-length" => length = v.trim().parse().unwrap_or(0),
                    _ => {}
                }
            }
            let mut body = vec![0; length];
            let _ = reader.read_exact(&mut body);
            let mut parts = first.split_whitespace();
            let (method, path) = (parts.next().unwrap_or(""), parts.next().unwrap_or(""));
            let path = path.strip_prefix("/PaperMeister/api/v1/").unwrap_or(path);
            let (status, answer) = route(method, path, &user);
            let mut out = stream;
            let _ = write!(
                out,
                "HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                answer.len()
            );
            let _ = out.write_all(&answer);
        }
    });
    url
}

const INSTALLER: &[u8] = b"MZ an installer";

/// The usual server: alice is registered, her one source was synced at 01:56 UTC; it offers
/// version 9.9.9 with the right or a wrong sum.
fn server(wrong_sum: bool) -> String {
    stub(Box::new(move |_method, path, user| {
        let ok = |v: Value| (200, v.to_string().into_bytes());
        match path {
            "me" if user == "alice" => ok(json!({"id": "alice", "server_version": "9.9.9"})),
            "me" => (
                401,
                br#"{"error": "unauthorized", "detail": "unknown user ID"}"#.to_vec(),
            ),
            "sources" => ok(json!([{"id": 7, "last_snapshot_at": "2026-12-22T01:56:00+00:00"}])),
            "sync-client" => {
                let sum = if wrong_sum {
                    "0".repeat(64)
                } else {
                    hex::encode(Sha256::digest(INSTALLER))
                };
                ok(json!({"version": "9.9.9", "size": INSTALLER.len(), "sha256": sum}))
            }
            "sync-client/9.9.9/installer" => (200, INSTALLER.to_vec()),
            _ => (404, b"{}".to_vec()),
        }
    }))
}

/// One test at a time: the settings folder and the language are the process's.
struct Env {
    _lock: MutexGuard<'static, ()>,
    dir: tempfile::TempDir,
}

fn env() -> Env {
    let lock = crate::TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let dir = tempfile::tempdir().unwrap();
    // SAFETY: tests that read these hold TEST_LOCK.
    unsafe {
        std::env::set_var("PMSYNC_CONFIG_DIR", dir.path().join("cfg"));
        std::env::set_var("PMSYNC_DATA_DIR", dir.path().join("data"));
    }
    let prefs = Preferences {
        language: "ko".into(),
        ..Preferences::default()
    };
    config::save(&prefs).unwrap();
    i18n::set_language("ko");
    Env { _lock: lock, dir }
}

/// Looks the fake watcher gives, one list a tick; then nothing.
struct FakeTicker {
    looks: VecDeque<Vec<Look>>,
    allowed: Arc<Mutex<Vec<String>>>,
    soon: Arc<AtomicBool>,
    /// Hold each tick until told (a look that takes a while).
    gate: Option<Receiver<()>>,
}

impl Ticker for FakeTicker {
    fn tick(&mut self, _s: &Server, _src: &[SourceConfig], _h: Option<Heard<'_>>) -> Vec<Look> {
        if let Some(gate) = &self.gate {
            let _ = gate.recv();
        }
        self.looks.pop_front().unwrap_or_default()
    }
    fn look_soon(&mut self) {
        self.soon.store(true, Ordering::SeqCst);
    }
    fn allow(&mut self, cfg: &SourceConfig) {
        self.allowed.lock().unwrap().push(cfg.name.clone());
    }
}

#[derive(Default, Clone)]
struct Seen {
    said: Arc<Mutex<Vec<String>>>,
    ran: Arc<Mutex<Vec<String>>>,
    synced: Arc<Mutex<Vec<(String, bool)>>>,
    allowed: Arc<Mutex<Vec<String>>>,
    soon: Arc<AtomicBool>,
}

fn report(name: &str) -> Report {
    Report {
        source: name.into(),
        items: 3,
        summary: json!({"items": {"added": 3, "updated": 0, "removed": 0, "unchanged": 0}}),
        uploaded: 2,
        upload_bytes: 2_000_000,
        ..Report::default()
    }
}

/// The app with fakes around it. `sync`: what a sync of a source gives.
fn app_with(
    updates: bool,
    looks: Vec<Vec<Look>>,
    gate: Option<Receiver<()>>,
    sync: impl Fn(&str, bool) -> Result<Report, SyncError> + Send + Sync + 'static,
) -> (App, Seen) {
    let seen = Seen::default();
    let (s1, s2, s3) = (seen.said.clone(), seen.ran.clone(), seen.ran.clone());
    let synced = seen.synced.clone();
    let hooks = Hooks {
        sync: Arc::new(move |_server, src, _cache, opts, _tell| {
            synced
                .lock()
                .unwrap()
                .push((src.name.clone(), opts.allow_mass_removal));
            src.server_id = Some(9);
            sync(&src.name, opts.allow_mass_removal)
        }),
        notify: Box::new(move |text| s1.lock().unwrap().push(text.to_owned())),
        wake: Box::new(|| {}),
        install: Box::new(move |path, bg| {
            s2.lock().unwrap().push(format!(
                "install {} {bg}",
                path.file_name().unwrap().to_string_lossy()
            ));
            Ok(())
        }),
        quit: Box::new(move || s3.lock().unwrap().push("quit".into())),
        updates,
    };
    let ticker = FakeTicker {
        looks: looks.into(),
        allowed: seen.allowed.clone(),
        soon: seen.soon.clone(),
        gate,
    };
    (App::start(hooks, Box::new(ticker), false), seen)
}

fn plain() -> (App, Seen) {
    app_with(false, vec![], None, |name, _| Ok(report(name)))
}

fn until(app: &App, what: &str, done: impl Fn(&Model) -> bool) {
    let end = Instant::now() + Duration::from_secs(10);
    while Instant::now() < end {
        if done(&app.model()) {
            return;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let m = app.model();
    panic!(
        "not {what}: updating {}, note {:?}, log {:?}",
        m.updating, m.update_note, m.log
    );
}

fn log(app: &App) -> String {
    app.model().log.join("\n")
}

fn login(app: &App, url: &str, user: &str) {
    {
        let mut m = app.model();
        m.server_text = url.into();
        m.user_text = user.into();
    }
    app.check_login();
    until(app, "checked", |m| m.login != Login::Checking);
}

fn logged_in(app: &App, env: &Env) {
    login(app, &server(false), "alice");
    let papers = env.dir.path().join("papers");
    std::fs::create_dir_all(&papers).unwrap();
    app.add_folder(&papers.display().to_string(), "Papers")
        .unwrap();
}

#[test]
fn confirm_checks_the_id_and_remembers_it() {
    let _env = env();
    let (app, _) = plain();
    let url = server(false);
    login(&app, &url, "mallory");
    assert_eq!(app.model().login, Login::Unregistered);
    assert!(app.model().login.text().contains("등록되지 않은 ID"));
    assert_eq!(config::load().unwrap().user_id, "");

    login(&app, &url, "alice");
    assert!(app.model().login.text().contains("9.9.9"));
    let prefs = config::load().unwrap();
    assert_eq!(
        (prefs.server.as_str(), prefs.user_id.as_str()),
        (url.as_str(), "alice")
    );
    until(&app, "the last syncs", |m| m.last_sync.contains_key(&7));

    login(&app, "", "alice");
    assert_eq!(app.model().login, Login::Missing);
    login(&app, "http://127.0.0.1:9", "alice");
    assert_eq!(
        app.model().login.text(),
        "서버에 닿지 않습니다: ConnectionError"
    );
}

#[test]
fn the_server_address_starts_filled_in() {
    let _env = env();
    let (app, _) = plain();
    assert_eq!(app.model().server_text, config::DEFAULT_SERVER);
}

#[test]
fn sync_needs_a_login_and_a_source() {
    let env = env();
    let (app, _) = plain();
    assert!(!app.model().can_sync());
    assert_eq!(
        app.model().sync_blocked().unwrap(),
        "먼저 서버 주소와 ID를 넣고 [확인]을 누르세요."
    );
    login(&app, &server(false), "alice");
    assert!(!app.model().can_sync()); // no sources yet
    assert_eq!(
        app.model().sync_blocked().unwrap(),
        "먼저 폴더나 Zotero 라이브러리를 추가하세요."
    );
    app.add_folder(&env.dir.path().display().to_string(), "")
        .unwrap();
    assert!(app.model().can_sync());
    assert_eq!(app.model().sync_blocked(), None);
}

#[test]
fn sources_are_listed_saved_and_removed() {
    let env = env();
    let (app, _) = plain();
    app.add_folder(&env.dir.path().display().to_string(), "Papers")
        .unwrap();
    assert_eq!(config::load().unwrap().sources[0].name, "Papers");
    assert_eq!(kind_label(&app.model().prefs.sources[0].kind), "폴더");
    assert_eq!(
        app.add_folder("/elsewhere", "Papers").unwrap_err(),
        "\"Papers\" 이름의 소스가 이미 있습니다."
    );
    app.ask_remove("Papers");
    assert_eq!(app.model().asks[0], Ask::Remove("Papers".into()));
    app.answer(false);
    assert_eq!(config::load().unwrap().sources.len(), 1);
    app.ask_remove("Papers");
    app.answer(true);
    assert!(config::load().unwrap().sources.is_empty() && app.model().asks.is_empty());
}

#[test]
fn a_sync_runs_on_the_engine_and_logs() {
    let env = env();
    let (app, seen) = plain();
    logged_in(&app, &env);
    app.start_sync(None, HashSet::new());
    until(&app, "synced", |m| m.status == "끝");
    let text = log(&app);
    assert!(text.contains("— Papers"), "{text}");
    assert!(
        text.contains("  항목 3 (+3 ~0 -0), 올림 2 (2.0 MB)"),
        "{text}"
    );
    assert_eq!(*seen.synced.lock().unwrap(), [("Papers".to_owned(), false)]);
    assert_eq!(config::load().unwrap().sources[0].server_id, Some(9)); // the id it was given
    assert!(seen.soon.load(Ordering::SeqCst));
}

#[test]
fn a_mass_removal_is_asked_about_and_resent_only_if_allowed() {
    let env = env();
    let (app, seen) = app_with(false, vec![], None, |name, allow| {
        if allow {
            return Ok(report(name));
        }
        Err(SyncError::Server(client::Error::Server {
            status: 409,
            body: json!({"error": "mass_removal", "detail": "…", "removing": 5, "live": 6}),
        }))
    });
    logged_in(&app, &env);
    app.start_sync(None, HashSet::new());
    until(&app, "refused", |m| !m.asks.is_empty());
    assert!(log(&app).contains("  멈춤: 항목 6개 중 5개를 지우는 동기화"));
    assert_eq!(app.model().status, "끝 — 로그를 보세요");
    assert_eq!(app.model().asks[0], Ask::MassRemoval("Papers".into()));
    app.answer(false);
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(seen.synced.lock().unwrap().len(), 1);

    app.start_sync(None, HashSet::new());
    until(&app, "refused again", |m| !m.asks.is_empty());
    app.answer(true);
    until(&app, "sent again", |m| m.status == "끝");
    assert_eq!(
        seen.synced.lock().unwrap().last().unwrap(),
        &("Papers".to_owned(), true)
    );
}

#[test]
fn progress_text_status_line_has_rate_and_time_left() {
    let _env = env();
    let p = Progress::Uploaded {
        done: 1,
        total: 4,
        name: "a.pdf".into(),
        size: 2_000_000,
        sent: 2_000_000,
        elapsed: 1.0,
    };
    let (line, status) = progress_text("P", &p);
    assert_eq!(line, "  [1/4] a.pdf (2.0 MB)");
    assert!(
        status.contains("2.0 MB/s") && status.contains("남은 시간 약 0:03"),
        "{status}"
    );
    assert_eq!(mb(1_234_567_890.0), "1,234.6 MB");
    assert_eq!(clock(3725.0), "1:02:05");
}

#[test]
fn the_window_switches_to_english_and_remembers_it() {
    let _env = env();
    let (app, _) = plain();
    app.set_language("en");
    assert_eq!(config::load().unwrap().language, "en");
    assert_eq!(
        Login::Missing.text(),
        "Enter the server address and your ID."
    );
    i18n::set_language("ko");
}

fn sent_look(n: usize) -> Look {
    Look {
        source: "Papers".into(),
        kind: "sent",
        new: n,
        changes: vec![],
        unready: vec![],
        refused: vec![],
        report: Some(Report {
            uploaded: n,
            upload_bytes: 2_000_000,
            ..Report::default()
        }),
        error: String::new(),
    }
}

fn look(kind: &'static str) -> Look {
    Look {
        kind,
        new: 0,
        report: None,
        ..sent_look(0)
    }
}

fn watching(looks: Vec<Vec<Look>>, env: &Env) -> (App, Seen) {
    let (app, seen) = app_with(false, looks, None, |name, _| Ok(report(name)));
    logged_in(&app, env);
    // Synced once before: there is a record of what was sent.
    let base = app.with(|m| {
        m.prefs.sources[0].server_id = Some(7);
        m.server.as_ref().unwrap().base.clone()
    });
    sent::remember(&base, 7, &[], &HashSet::new(), false);
    (app, seen)
}

#[test]
fn watching_is_remembered_and_says_what_went() {
    let env = env();
    let (app, seen) = watching(vec![vec![sent_look(3)]], &env);
    app.set_watch(true);
    until(&app, "looked", |m| m.status == "지켜보는 중");
    assert!(config::load().unwrap().watch);
    assert!(log(&app).contains("Papers: 새 PDF 3편을 보냈습니다 (2.0 MB)"));
    assert_eq!(*seen.said.lock().unwrap(), ["새 PDF 3편을 올렸습니다."]);
    app.set_watch(false);
    assert!(!config::load().unwrap().watch);
}

#[test]
fn the_same_trouble_is_said_once() {
    let env = env();
    let away = || Look {
        error: "no route".into(),
        ..look("away")
    };
    let (app, seen) = watching(
        vec![
            vec![away()],
            vec![away()],
            vec![look("quiet")],
            vec![away()],
        ],
        &env,
    );
    app.set_watch(true);
    for _ in 0..3 {
        app.send(Command::Tick);
    }
    until(&app, "said twice", |m| {
        m.log.iter().filter(|l| l.contains("닿지 않아")).count() == 2
    });
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(log(&app).matches("닿지 않아").count(), 2);
    assert!(seen.said.lock().unwrap().is_empty());
}

#[test]
fn many_new_pdfs_wait_for_the_button() {
    let env = env();
    let held = || Look {
        new: 340,
        ..look("held")
    };
    let (app, seen) = watching(vec![vec![held()], vec![held()], vec![sent_look(340)]], &env);
    app.set_watch(true);
    app.send(Command::Tick);
    until(&app, "held", |m| m.held_total() == 340);
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(seen.said.lock().unwrap().len(), 1); // told once, not every minute
    app.allow_held();
    until(&app, "sent", |m| {
        m.held.is_empty() && m.status == "지켜보는 중"
    });
    assert_eq!(*seen.allowed.lock().unwrap(), ["Papers"]);
}

#[test]
fn what_waits_for_a_sync_is_listed() {
    let env = env();
    let waiting = || Look {
        changes: vec![
            Change {
                kind: "gone",
                name: "a/old.pdf".into(),
                to: String::new(),
            },
            Change {
                kind: "moved",
                name: "b.pdf".into(),
                to: "c/b.pdf".into(),
            },
            Change {
                kind: "edited",
                name: "d.pdf".into(),
                to: String::new(),
            },
        ],
        ..look("quiet")
    };
    let away = Look {
        error: "x".into(),
        ..look("away")
    };
    let (app, seen) = watching(
        vec![
            vec![waiting()],
            vec![away],
            vec![waiting()],
            vec![look("quiet")],
        ],
        &env,
    );
    app.set_watch(true);
    until(&app, "listed", |m| m.change_rows().len() == 3);
    {
        let m = app.model();
        let rows: Vec<(String, &str, &str, &str)> = m
            .change_rows()
            .iter()
            .map(|(s, c)| (change_label(c.kind), c.name.as_str(), c.to.as_str(), *s))
            .collect();
        assert_eq!(
            rows,
            [
                ("없어짐".to_owned(), "a/old.pdf", "", "Papers"),
                ("옮김".to_owned(), "b.pdf", "c/b.pdf", "Papers"),
                ("내용 바뀜".to_owned(), "d.pdf", "", "Papers")
            ]
        );
    }
    for _ in 0..2 {
        app.send(Command::Tick); // the server away: the list stays; told once
    }
    std::thread::sleep(Duration::from_millis(200));
    assert_eq!(app.model().change_rows().len(), 3);
    assert_eq!(seen.said.lock().unwrap().len(), 1);
    app.send(Command::Tick);
    until(&app, "emptied", |m| m.change_rows().is_empty());
}

#[test]
fn a_sync_waits_for_the_watcher() {
    let env = env();
    let (open, gate) = mpsc::channel();
    let (app, seen) = app_with(false, vec![vec![sent_look(1)]], Some(gate), |name, _| {
        Ok(report(name))
    });
    logged_in(&app, &env);
    app.with(|m| m.prefs.watch = true);
    app.send(Command::Tick);
    until(&app, "looking", |m| m.looking);
    app.start_sync(None, HashSet::new());
    assert_eq!(
        app.model().status,
        "지켜보기가 올리는 중 — 끝나면 동기화합니다"
    );
    assert!(seen.synced.lock().unwrap().is_empty());
    drop(open); // the look ends
    until(&app, "synced", |m| {
        m.status == "끝" || m.status == "끝 — 로그를 보세요"
    });
    assert_eq!(seen.synced.lock().unwrap().len(), 1);
}

#[test]
fn an_update_is_offered_and_installed_on_a_press() {
    let _env = env();
    let (app, seen) = app_with(true, vec![], None, |name, _| Ok(report(name)));
    login(&app, &server(false), "alice");
    until(&app, "offered", |m| m.offer.is_some() && !m.updating);
    assert!(app.model().offer_line().contains("9.9.9"));
    assert_eq!(seen.said.lock().unwrap().len(), 1);
    assert!(seen.ran.lock().unwrap().is_empty()); // not by itself
    app.check_update();
    until(&app, "asked again", |m| !m.updating);
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(seen.said.lock().unwrap().len(), 1); // told once

    app.with(|m| m.looking = true); // an upload under way
    app.start_update();
    until(&app, "waiting", |m| {
        m.offer_text.contains("올리기가 끝나면")
    });
    assert!(seen.ran.lock().unwrap().is_empty());
    app.with(|m| m.looking = false);
    let ran = seen.ran.clone();
    let end = Instant::now() + Duration::from_secs(10);
    while ran.lock().unwrap().len() < 2 && Instant::now() < end {
        std::thread::sleep(Duration::from_millis(20));
    }
    assert_eq!(
        *ran.lock().unwrap(),
        ["install PaperMeisterSync_v9.9.9_Setup.exe false", "quit"]
    );
}

#[test]
fn an_update_that_fails_leaves_the_program_running() {
    let _env = env();
    let (app, seen) = app_with(true, vec![], None, |name, _| Ok(report(name)));
    login(&app, &server(true), "alice");
    until(&app, "offered", |m| m.offer.is_some() && !m.updating);
    app.start_update();
    until(&app, "failed", |m| !m.updating);
    assert!(seen.ran.lock().unwrap().is_empty());
    assert!(
        log(&app).contains("업데이트를 받지 못했습니다: the file is not the one the server named")
    );
    assert!(app.model().offer_text.is_empty());
}

#[test]
fn a_time_from_the_server_reads_as_seconds() {
    assert_eq!(parse_iso("1970-01-01T00:00:00Z"), Some(0));
    assert_eq!(
        parse_iso("2026-12-22T10:56:01.5+09:00"),
        Some(1_797_904_561)
    );
    assert_eq!(parse_iso("2026-12-22T01:56:01+00:00"), Some(1_797_904_561));
    assert_eq!(parse_iso("not a time"), None);
    assert_eq!(short_time(None), "—");
    assert_eq!(short_time(Some("")), "—");
}

/// Every `t("…")`/`tr("…")` the window shows has an English line (a missing one would show
/// Korean in an English window).
#[test]
fn every_korean_text_has_english() {
    let sources = [
        include_str!("../app.rs"),
        include_str!("../../../pmsync-gui/src/main.rs"),
    ];
    let mut used = Vec::new();
    for src in sources {
        // A Windows checkout has CRLF; rustc reads it as LF.
        let src = &src.replace("\r\n", "\n");
        for call in ["t(", "tr("] {
            for (i, _) in src.match_indices(call) {
                let before = src[..i].chars().last();
                if before.is_some_and(|c| c.is_alphanumeric() || c == '_' || c == '.') {
                    continue;
                }
                let rest = src[i + call.len()..].trim_start();
                let Some(lit) = rest.strip_prefix('"') else {
                    continue;
                };
                // The literal, as Rust reads it: `\` + newline + indentation is nothing.
                let (mut text, mut chars) = (String::new(), lit.chars().peekable());
                while let Some(c) = chars.next() {
                    match c {
                        '"' => break,
                        '\\' => match chars.next() {
                            Some('\n') => {
                                while chars.peek().is_some_and(|c| c.is_whitespace()) {
                                    chars.next();
                                }
                            }
                            Some('n') => text.push('\n'),
                            Some(other) => text.push(other),
                            None => {}
                        },
                        _ => text.push(c),
                    }
                }
                used.push(text);
            }
        }
    }
    assert!(used.len() > 50, "{}", used.len());
    let missing: Vec<&String> = used
        .iter()
        .filter(|u| !i18n::EN.iter().any(|(ko, _)| ko == u))
        .collect();
    assert!(missing.is_empty(), "{missing:?}");
}

/// [업데이트 확인]: the answer is said in the window, even "none", and not in the tray.
#[test]
fn an_update_checked_by_hand_says_what_it_found() {
    let _env = env();
    let none = stub(Box::new(|_m, path, user| match path {
        "me" if user == "alice" => (
            200,
            br#"{"id": "alice", "server_version": "9.9.9"}"#.to_vec(),
        ),
        "sync-client" => (200, br#"{"version": null}"#.to_vec()),
        "sources" => (200, b"[]".to_vec()),
        _ => (404, b"{}".to_vec()),
    }));
    let (app, seen) = app_with(true, vec![], None, |name, _| Ok(report(name)));
    app.with(|m| m.server = Some(Server::new(&none, "alice")));
    app.check_update(); // as by itself
    until(&app, "asked", |m| !m.updating);
    assert!(app.model().update_note.is_empty()); // unasked: nothing said
    app.check_update_by_hand();
    until(&app, "answered", |m| {
        !m.updating && !m.update_note.is_empty()
    });
    assert_eq!(
        app.model().update_note,
        format!("최신 버전입니다 ({}).", crate::VERSION)
    );

    // A new one: offered in the window, no balloon. The saved login is cleared first: the
    // app would log in by itself, to the server above, and ask that one.
    config::save(&Preferences {
        language: "ko".into(),
        ..Preferences::default()
    })
    .unwrap();
    let (app, seen2) = app_with(true, vec![], None, |name, _| Ok(report(name)));
    app.with(|m| m.server = Some(Server::new(&server(false), "alice")));
    app.check_update_by_hand();
    until(&app, "offered", |m| m.offer.is_some() && !m.updating);
    assert!(app.model().update_note.is_empty());
    assert!(seen2.said.lock().unwrap().is_empty());

    // No server to answer: why, in the window.
    app.with(|m| m.server = Some(Server::new("http://127.0.0.1:9/PaperMeister", "alice")));
    app.check_update_by_hand();
    until(&app, "failed", |m| {
        !m.updating
            && m.update_note
                .starts_with("업데이트를 확인하지 못했습니다: ")
    });
    assert!(seen.said.lock().unwrap().is_empty());
}

#[test]
fn a_zotero_source_shows_its_collections_by_name() {
    let _env = env();
    let mut src = SourceConfig {
        name: "Zotero".into(),
        kind: "zotero".into(),
        library_id: "6518039".into(),
        collections: vec!["TRIL".into(), "DIAT".into()],
        ..SourceConfig::default()
    };
    assert_eq!(describe(&src), "library 6518039 · TRIL, DIAT"); // as 0.5 wrote them
    src.collection_names = vec!["Trilobites".into(), "Diatoms".into()];
    assert_eq!(describe(&src), "library 6518039 · Trilobites, Diatoms");
    let mut many = src.clone();
    many.collections = (0..40).map(|i| format!("K{i}")).collect();
    many.collection_names = (0..40).map(|i| format!("C{i}")).collect();
    i18n::set_language("ko");
    assert_eq!(
        describe_short(&many),
        "library 6518039 · C0, C1, C2 외 37개"
    );
    assert!(describe(&many).ends_with("C38, C39"));
    // Written only when there are names: 0.5's files stay as they were.
    let plain = serde_json::to_value(SourceConfig::default()).unwrap();
    assert!(plain.get("collection_names").is_none());
}

/// The top of the window: one sentence for how things stand, the most pressing first.
#[test]
fn the_overview_says_how_things_stand() {
    let env = env();
    let (app, _) = plain();
    let now = |app: &App| {
        let o = app.model().overview();
        (o.tone, o.head)
    };
    app.with(|m| m.prefs.server.clear());
    assert_eq!(now(&app), (Tone::Setup, "서버에 연결하세요".into()));
    login(&app, &server(false), "alice");
    assert_eq!(now(&app), (Tone::Setup, "보낼 곳을 추가하세요".into()));
    app.add_folder(&env.dir.path().display().to_string(), "Papers")
        .unwrap();
    assert_eq!(
        now(&app),
        (Tone::Waiting, "아직 보내지 않은 소스가 1개 있습니다".into())
    );

    until(&app, "the last syncs", |m| m.last_sync.contains_key(&7));
    app.with(|m| m.prefs.sources[0].server_id = Some(7));
    // Not watching: when, not "all up to date" — it cannot know.
    let (tone, head) = now(&app);
    assert_eq!(tone, Tone::Good);
    assert!(head.starts_with("마지막 동기화 "), "{head}");
    app.with(|m| m.prefs.watch = true);
    assert_eq!(now(&app), (Tone::Good, "모두 최신입니다".into()));
    app.with(|m| m.counts.insert(7, (8, 10)));
    assert_eq!(now(&app).1, "새 PDF를 지켜보고 있습니다"); // two are not there
    assert!(app.model().overview().detail.contains("PDF 2개"));

    app.with(|m| m.held.insert("Papers".into(), 340));
    assert_eq!(
        now(&app),
        (Tone::Waiting, "새 PDF 340편이 기다립니다".into())
    );
    app.with(|m| m.trouble.insert("Papers".into(), "x".into()));
    assert_eq!(now(&app).0, Tone::Trouble);
    app.with(|m| m.progress = Some((3, 8)));
    let o = app.model().overview();
    assert_eq!(
        (o.tone, o.head.as_str(), o.part),
        (Tone::Busy, "올리는 중 3 / 8", Some(0.375))
    );
}

#[test]
fn a_failed_sync_stays_said_until_one_goes_through() {
    let env = env();
    let fail = Arc::new(AtomicBool::new(true));
    let f = fail.clone();
    let (app, _) = app_with(false, vec![], None, move |name, _| {
        let mut r = report(name);
        if f.load(Ordering::SeqCst) {
            r.failed.push("a.pdf: no".into());
        }
        Ok(r)
    });
    logged_in(&app, &env);
    app.start_sync(None, HashSet::new());
    until(&app, "failed", |m| m.sync_failed);
    assert_eq!(app.model().overview().tone, Tone::Trouble);
    fail.store(false, Ordering::SeqCst);
    app.start_sync(None, HashSet::new());
    until(&app, "through", |m| !m.sync_failed && !m.busy());
    assert_ne!(app.model().overview().tone, Tone::Trouble);
}

#[test]
fn numbers_and_times_in_the_window() {
    assert_eq!(
        (grouped(7), grouped(3120), grouped(1_234_567)),
        ("7".into(), "3,120".into(), "1,234,567".into())
    );
    assert_eq!(stamp_len("12-22 10:56 Papers: x"), 12);
    assert_eq!(stamp_len("  항목 3"), 0);
    assert_eq!(stamp_len("짧음"), 0);
}

/// What did not go is not said to have gone (kopridesktop, 12-23: 70 block pages, "sent 70").
#[test]
fn the_watcher_says_only_what_went() {
    let _env = env();
    let mut l = sent_look(0);
    l.new = 71;
    let r = l.report.as_mut().unwrap();
    r.not_pdf = (0..70).map(|n| format!("{n}.pdf: not a PDF")).collect();
    r.uploaded = 1;
    assert_eq!(
        look_text(&l),
        "새 PDF 1편을 보냈습니다 (2.0 MB). PDF가 아닌 파일 70개는 보내지 않았습니다"
    );
    l.new = 70;
    assert_eq!(look_text(&l), "PDF가 아닌 파일 70개는 보내지 않았습니다");
}

#[test]
fn files_that_could_not_be_sent_are_listed_and_kept_said() {
    let env = env();
    let (app, _) = plain();
    logged_in(&app, &env);
    let bad = |item: &str| Problem {
        item: item.into(),
        key: item.into(),
        name: item.into(),
        kind: "html".into(),
        why: String::new(),
        mark: String::new(),
    };
    let base = app.model().server.as_ref().unwrap().base.clone();
    problems::replace(&base, 7, &[bad("a.pdf"), bad("b.pdf")]);
    app.with(|m| {
        m.prefs.watch = true;
        m.prefs.sources[0].server_id = Some(7);
        m.last_sync.insert(7, "2026-12-23T01:00:00Z".into());
        m.read_problems();
    });
    assert_eq!(app.model().problem_rows().len(), 2);
    let o = app.model().overview();
    assert_eq!(
        (o.tone, o.head.as_str()),
        (Tone::Waiting, "보내지 못한 파일이 2개 있습니다")
    );
    problems::replace(&base, 7, &[]);
    app.with(Model::read_problems);
    assert_eq!(app.model().overview().head, "모두 최신입니다");
}

#[test]
fn the_log_is_kept_in_a_file() {
    let env = env();
    let (app, _) = plain();
    app.keep_log(env.dir.path());
    app.say("한 줄");
    let text = std::fs::read_to_string(env.dir.path().join("pmsync.log")).unwrap();
    assert!(text.ends_with(" 한 줄\n"), "{text}");
}

/// As kopridesktop's log showed it (12-23): cut at 20 without a word, in English, timed twice.
#[test]
fn the_log_names_what_it_leaves_out() {
    let env = env();
    let (app, _) = app_with(false, vec![], None, |name, _| {
        let mut r = report(name);
        r.problems = (0..70)
            .map(|n| Problem {
                item: format!("I{n}"),
                key: format!("K{n}"),
                name: format!("paper {n}.pdf"),
                kind: "html".into(),
                why: String::new(),
                mark: String::new(),
            })
            .collect();
        r.not_pdf = r.problems.iter().map(|p| p.name.clone()).collect();
        Ok(r)
    });
    app.keep_log(env.dir.path());
    logged_in(&app, &env);
    app.start_sync(None, HashSet::new());
    until(&app, "synced", |m| m.status == "끝");
    let shown = log(&app);
    assert_eq!(shown.matches("paper ").count(), 20);
    assert!(shown.contains("paper 0.pdf: PDF가 아니라 웹 페이지(HTML)입니다."));
    assert!(shown.contains("외 50개. 전체는 [목록 보기]에"));
    let file = std::fs::read_to_string(env.dir.path().join("pmsync.log")).unwrap();
    assert_eq!(file.matches("paper ").count(), 70);

    app.say("12-23 11:39 Papers: x");
    let file = std::fs::read_to_string(env.dir.path().join("pmsync.log")).unwrap();
    assert_eq!(file.lines().last(), Some("12-23 11:39 Papers: x"));
}
