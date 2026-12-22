//! `PaperMeisterSync` — the window. The same screen and behaviour as the Python pmsync 0.5
//! window (`pmsync/window.py`); its logic is `pmsync::app`, this draws it.
//!
//!   PaperMeisterSync [--background] [--self-test]
//!
//! `--background` (the start with Windows, and an update that started in the tray) leaves it
//! in the tray when watching is on. A second start shows the window of the first. Closing the
//! window while watching leaves it in the tray; [끝내기] in the tray's menu ends it.
//! `--self-test` opens the window and closes it at once with 0 — the build's smoke test; with
//! `PMSYNC_SCREENSHOT=<file.png>` it first saves what it drew there (CI keeps it, to be seen).
//!
//! All its fonts come from the operating system (`pmsync::fonts`).

// No console window behind the program on Windows (release builds).
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod icon;
mod png;
mod single;
#[cfg(windows)]
mod tray;

use std::collections::{BTreeSet, HashSet};
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use eframe::egui;
use pmsync::app::{self, App, Hooks, Model};
use pmsync::config::{self, SourceConfig};
use pmsync::fonts::{FontFile, UiFonts};
use pmsync::i18n::{self, t, tr};
use pmsync::sources::zotero::{self, CollectionNode, Tick};
use pmsync::watch::Watcher;

/// Show the window at the next pass (the tray, a second start).
static SHOW: AtomicBool = AtomicBool::new(false);
/// Ending for real: a close is not a hide.
static QUITTING: AtomicBool = AtomicBool::new(false);

fn font_data(f: &FontFile) -> Arc<egui::FontData> {
    let mut data = egui::FontData::from_owned(f.bytes.clone());
    data.index = f.index;
    Arc::new(data)
}

/// egui's font table from the OS fonts: text fonts, then symbols; fixed width first for code.
fn definitions(fonts: &UiFonts) -> egui::FontDefinitions {
    let mut defs = egui::FontDefinitions::empty();
    let text: Vec<String> = fonts.text.iter().map(|f| f.name.clone()).collect();
    let symbols: Vec<String> = fonts.symbols.iter().map(|f| f.name.clone()).collect();
    let mono: Vec<String> = fonts.mono.iter().map(|f| f.name.clone()).collect();
    for f in fonts.text.iter().chain(&fonts.mono).chain(&fonts.symbols) {
        defs.font_data.insert(f.name.clone(), font_data(f));
    }
    defs.families.insert(
        egui::FontFamily::Proportional,
        [text.clone(), symbols.clone()].concat(),
    );
    defs.families
        .insert(egui::FontFamily::Monospace, [mono, text, symbols].concat());
    defs
}

/// What a click asks for; done once the model is no longer locked for drawing.
enum Action {
    Login,
    Language(String),
    Update,
    CheckUpdate,
    PickFolder,
    AddFolder(String, String),
    AddZotero(Box<SourceConfig>),
    Remove(String),
    Sync,
    Watch(bool),
    Autostart(bool),
    AllowHeld,
    Answer(bool),
}

/// The dialogs' width, and their fields': a modal sizes itself to its content, and its
/// fields to what is left — fixed, or they shrink to a few letters (kopridesktop, 12-22).
const DIALOG_WIDTH: f32 = 600.0;
const FIELD_WIDTH: f32 = 400.0;
/// The Zotero dialog's two fields, for the self-test to put the cursor in.
const ZOTERO_ID: &str = "zotero user id";
const ZOTERO_KEY: &str = "zotero api key";

#[derive(Default)]
struct FolderForm {
    path: String,
    name: String,
}

/// The collections, as the Web API gave them, once asked.
type Loading = Arc<std::sync::Mutex<Option<Result<Vec<CollectionNode>, String>>>>;

struct ZoteroForm {
    name: String,
    library: String,
    key: String,
    folder: String,
    /// The ticked collections (`zotero::tick`): all of them when they are loaded.
    ticked: BTreeSet<String>,
    tree: Option<Vec<CollectionNode>>,
    loading: Option<Loading>,
    load_error: String,
    /// Zotero's data folder was where Zotero puts it: shown, not to be changed. Otherwise
    /// [찾아보기] chooses one (the field itself is never typed in, on Windows).
    found: bool,
}

impl Default for ZoteroForm {
    fn default() -> Self {
        // Zotero's own folder where it keeps it by default, if there.
        let found = zotero::default_data_dir();
        Self {
            name: "Zotero".into(),
            library: String::new(),
            key: String::new(),
            found: found.is_some(),
            folder: found.map(|d| d.display().to_string()).unwrap_or_default(),
            ticked: BTreeSet::new(),
            tree: None,
            loading: None,
            load_error: String::new(),
        }
    }
}

impl ZoteroForm {
    /// Ask the Web API for the library's collections, on a thread; `wake` when they come.
    fn load(&mut self, wake: egui::Context) {
        let slot: Loading = Arc::default();
        let (library, key, into) = (
            self.library.trim().to_owned(),
            self.key.trim().to_owned(),
            slot.clone(),
        );
        std::thread::spawn(move || {
            let got = zotero::list_collections(&library, &key)
                .map(|c| zotero::collection_tree(&c))
                .map_err(|e| e.to_string());
            *into.lock().unwrap_or_else(|e| e.into_inner()) = Some(got);
            wake.request_repaint();
        });
        self.loading = Some(slot);
        self.load_error.clear();
    }

    /// The collections to send, as (key, name): empty is the whole library (also when they
    /// were not loaded); None when they were and none is ticked.
    fn choice(&self) -> Option<Vec<(String, String)>> {
        match &self.tree {
            Some(tree) => zotero::choice(tree, &self.ticked),
            None => Some(Vec::new()),
        }
    }

    /// The answer, if it has come.
    fn poll(&mut self) {
        let Some(slot) = &self.loading else { return };
        let Some(got) = slot.lock().unwrap_or_else(|e| e.into_inner()).take() else {
            return;
        };
        self.loading = None;
        match got {
            Ok(tree) => {
                self.ticked.clear();
                zotero::set_ticks(&tree, &mut self.ticked, true);
                self.tree = Some(tree);
            }
            Err(e) => {
                self.load_error = t("컬렉션을 불러오지 못했습니다: {error}", &[("error", &e)])
            }
        }
    }
}

/// The self-test's Zotero dialog: filled in, with collections as if loaded, all ticked but one.
fn sample_zotero_form() -> ZoteroForm {
    let node = |key: &str, name: &str, children: Vec<CollectionNode>| CollectionNode {
        key: key.into(),
        name: name.into(),
        children,
    };
    let mut form = ZoteroForm {
        library: "6518039".into(),
        key: "abcdefghijklmnopqrstuvwx".into(),
        folder: r"C:\Users\someone\Zotero".into(),
        found: true,
        tree: Some({
            // As many as a real library shows, so the picture shows how many fit.
            let mut top = vec![
                node("ALGA", "Algae", vec![node("DIAT", "Diatoms", vec![])]),
                node(
                    "ARTH",
                    "Arthropods",
                    vec![
                        node("EURY", "Eurypterids", vec![]),
                        node("TRIL", "Trilobites", vec![]),
                    ],
                ),
                node("ZZZZ", "기타 문헌", vec![]),
            ];
            for (i, name) in [
                "Ammonoids",
                "Brachiopods",
                "Bryozoans",
                "Conodonts",
                "Corals",
                "Crinoids",
                "Echinoids",
                "Foraminifera",
                "Graptolites",
                "Ichnofossils",
                "Ostracods",
                "Palynology",
                "Radiolaria",
                "Sponges",
                "Stratigraphy",
                "Vertebrates",
                "고생물학 일반",
            ]
            .into_iter()
            .enumerate()
            {
                top.push(node(&format!("K{i:03}"), name, vec![]));
            }
            top.sort_by_key(|n| n.name.to_lowercase());
            top
        }),
        ..ZoteroForm::default()
    };
    if let Some(tree) = &form.tree {
        zotero::set_ticks(tree, &mut form.ticked, true);
    }
    form.ticked.remove("EURY");
    form
}

/// A collection with a box, and those below it (folded). The box of one with some below
/// ticks them all, or none; it is grey when only some are ticked.
fn collection_rows(ui: &mut egui::Ui, nodes: &[CollectionNode], ticked: &mut BTreeSet<String>) {
    for n in nodes {
        let state = zotero::tick(n, ticked);
        let row = |ui: &mut egui::Ui, ticked: &mut BTreeSet<String>| {
            let mut on = state == Tick::On;
            let part = state == Tick::Part;
            let changed = ui
                .scope(|ui| {
                    if part {
                        // A grey box (with egui's dash in it): neither ticked nor not.
                        let w = &mut ui.visuals_mut().widgets;
                        for v in [&mut w.inactive, &mut w.hovered, &mut w.active] {
                            v.bg_fill = egui::Color32::from_gray(150);
                        }
                    }
                    ui.add(egui::Checkbox::new(&mut on, &n.name).indeterminate(part))
                        .changed()
                })
                .inner;
            if changed {
                zotero::set_ticks(std::slice::from_ref(n), ticked, on);
            }
        };
        if n.children.is_empty() {
            ui.horizontal(|ui| {
                ui.add_space(ui.spacing().indent);
                row(ui, ticked);
            });
        } else {
            let id = ui.make_persistent_id(("collection", &n.key));
            // Folded; open to start with only where some are ticked (the self-test's sample).
            let open = state == Tick::Part;
            egui::collapsing_header::CollapsingState::load_with_default_open(ui.ctx(), id, open)
                .show_header(ui, |ui| row(ui, ticked))
                .body(|ui| collection_rows(ui, &n.children, ticked));
        }
    }
}

struct Gui {
    app: App,
    self_test: bool,
    /// The self-test's `paste`: this text is on the OS clipboard, and must arrive in the
    /// Zotero dialog's user ID and API key.
    paste: Option<String>,
    frames: u32,
    /// The pass whose picture is taken (`PMSYNC_SELF_TEST_FRAMES`; more leave time to click).
    shot_at: u32,
    shot: Option<std::path::PathBuf>,
    shot_done: Arc<AtomicBool>,
    has_tray: bool,
    /// Started in the tray (`--background` while watching): hide the window again at the
    /// first pass — eframe shows it after its first frame whatever the builder said.
    start_hidden: bool,
    told_of_tray: bool,
    server_text: String,
    user_text: String,
    selected: Option<String>,
    folder: Option<FolderForm>,
    zotero: Option<ZoteroForm>,
    warning: Option<String>,
    quit: Arc<dyn Fn() + Send + Sync>,
}

/// A folder from the OS's own dialog (Windows); elsewhere it is typed.
fn pick_folder(title: &str) -> Option<String> {
    #[cfg(windows)]
    {
        rfd::FileDialog::new()
            .set_title(title)
            .pick_folder()
            .map(|p| p.display().to_string())
    }
    #[cfg(not(windows))]
    {
        let _ = title;
        None
    }
}

impl Gui {
    fn draw(&mut self, ui: &mut egui::Ui, m: &Model) -> Vec<Action> {
        let mut act = Vec::new();
        let busy = m.busy();
        egui::Panel::top("login").show(ui, |ui| {
            ui.add_space(6.0);
            egui::Grid::new("login grid")
                .num_columns(2)
                .spacing([8.0, 6.0])
                .show(ui, |ui| {
                    ui.label(tr("서버"));
                    ui.horizontal(|ui| {
                        let wide = (ui.available_width() - 160.0).max(200.0);
                        ui.add(
                            egui::TextEdit::singleline(&mut self.server_text).desired_width(wide),
                        );
                        ui.label(tr("언어"));
                        let now = i18n::language();
                        let label = i18n::LANGUAGES
                            .iter()
                            .find(|(c, _)| *c == now)
                            .map_or("", |(_, l)| l);
                        ui.add_enabled_ui(!busy && !m.updating, |ui| {
                            egui::ComboBox::from_id_salt("language")
                                .selected_text(label)
                                .show_ui(ui, |ui| {
                                    for (code, name) in i18n::LANGUAGES {
                                        if ui.selectable_label(code == now, name).clicked()
                                            && code != now
                                        {
                                            act.push(Action::Language(code.to_owned()));
                                        }
                                    }
                                });
                        });
                    });
                    ui.end_row();
                    ui.label(tr("사용자 ID"));
                    ui.horizontal(|ui| {
                        ui.add(
                            egui::TextEdit::singleline(&mut self.user_text).desired_width(200.0),
                        );
                        let checking = m.login == app::Login::Checking;
                        if ui
                            .add_enabled(!m.syncing && !checking, egui::Button::new(tr("확인")))
                            .clicked()
                        {
                            act.push(Action::Login);
                        }
                        if checking {
                            ui.spinner();
                        }
                    });
                    ui.end_row();
                    ui.label("");
                    ui.label(m.login.text());
                    ui.end_row();
                });
            // The installed copy asks the server for a new version by itself every 6 hours;
            // [업데이트 확인] asks now.
            if m.updates || m.offer.is_some() {
                ui.horizontal(|ui| {
                    let mut check = ui.add_enabled(
                        m.server.is_some() && !m.updating,
                        egui::Button::new(tr("업데이트 확인")),
                    );
                    if let Some(why) = m.sync_blocked().filter(|_| m.server.is_none()) {
                        check = check.on_disabled_hover_text(why);
                    }
                    if check.clicked() {
                        act.push(Action::CheckUpdate);
                    }
                    if m.offer.is_some() {
                        if ui
                            .add_enabled(!m.updating, egui::Button::new(tr("업데이트")))
                            .clicked()
                        {
                            act.push(Action::Update);
                        }
                        ui.label(m.offer_line());
                    } else {
                        if m.updating {
                            ui.spinner();
                        }
                        ui.label(&m.update_note);
                    }
                });
            }
            ui.add_space(4.0);
        });

        egui::Panel::bottom("log")
            .resizable(true)
            .default_size(180.0)
            .show(ui, |ui| {
                ui.add_space(4.0);
                // The UI font, as 0.5's log: in Consolas's rows Malgun Gothic's Hangul stood
                // above the line, and the first row was cut at the top (kopridesktop, 12-22).
                let height = ui.text_style_height(&egui::TextStyle::Body);
                egui::ScrollArea::both()
                    .stick_to_bottom(true)
                    .auto_shrink(false)
                    .show_rows(ui, height, m.log.len(), |ui, rows| {
                        for line in &m.log[rows] {
                            ui.add(egui::Label::new(line.as_str()).selectable(true).extend());
                        }
                    });
            });

        egui::CentralPanel::default().show(ui, |ui| {
            ui.strong(tr("소스"));
            egui::ScrollArea::vertical().id_salt("sources").max_height(150.0).auto_shrink([false, true]).show(ui, |ui| {
                egui::Grid::new("sources grid").striped(true).num_columns(4).spacing([16.0, 4.0]).show(ui, |ui| {
                    for head in ["이름", "종류", "위치", "마지막 동기화"] {
                        ui.strong(tr(head));
                    }
                    ui.end_row();
                    for s in &m.prefs.sources {
                        let on = self.selected.as_deref() == Some(s.name.as_str());
                        if ui.selectable_label(on, &s.name).clicked() {
                            self.selected = Some(s.name.clone());
                        }
                        ui.label(app::kind_label(&s.kind));
                        ui.label(app::describe_short(s)).on_hover_text(app::describe(s));
                        let last = s.server_id.and_then(|id| m.last_sync.get(&id)).map(String::as_str);
                        ui.label(app::short_time(last));
                        ui.end_row();
                    }
                });
            });
            ui.horizontal(|ui| {
                if ui.button(tr("폴더 추가")).clicked() {
                    act.push(Action::PickFolder);
                }
                if ui.button(tr("Zotero 추가")).clicked() {
                    self.zotero = Some(ZoteroForm::default());
                }
                let chosen = self.selected.clone().filter(|n| m.prefs.source(n).is_some());
                if ui.add_enabled(chosen.is_some(), egui::Button::new(tr("빼기"))).clicked()
                    && let Some(name) = chosen
                {
                    act.push(Action::Remove(name));
                }
            });

            let rows = m.change_rows();
            if !rows.is_empty() {
                ui.separator();
                ui.label(t(
                    "서버에 아직 반영하지 않은 변경 {n}개 — [지금 동기화]를 누르면 반영합니다. \
                     없어진 파일은 서버의 이 소스에서도 빠지고, 내용이 바뀐 파일은 새 문서로 처리합니다.",
                    &[("n", &rows.len())],
                ));
                egui::ScrollArea::vertical().id_salt("changes").max_height(120.0).auto_shrink([false, true]).show(ui, |ui| {
                    egui::Grid::new("changes grid").striped(true).num_columns(4).spacing([16.0, 2.0]).show(ui, |ui| {
                        for head in ["변경", "파일", "지금 위치", "소스"] {
                            ui.strong(tr(head));
                        }
                        ui.end_row();
                        for (source, c) in rows {
                            ui.label(app::change_label(c.kind));
                            ui.label(&c.name).on_hover_text(&c.name);
                            ui.label(&c.to);
                            ui.label(source);
                            ui.end_row();
                        }
                    });
                });
            }

            ui.separator();
            ui.horizontal(|ui| {
                let mut button = ui.add_enabled(m.can_sync(), egui::Button::new(tr("지금 동기화")));
                if let Some(why) = m.sync_blocked() {
                    button = button.on_disabled_hover_text(why);
                }
                if button.clicked() {
                    act.push(Action::Sync);
                }
                if m.syncing || m.looking {
                    ui.spinner();
                }
                ui.label(&m.status);
            });
            ui.horizontal(|ui| {
                let mut watch = m.prefs.watch;
                if ui
                    .checkbox(&mut watch, tr("새 PDF 지켜보기"))
                    .on_hover_text(tr(
                        "새 PDF가 들어오면 저절로 올립니다. 지우거나 바꾼 것은 [지금 동기화]를 눌러야 반영합니다.",
                    ))
                    .changed()
                {
                    act.push(Action::Watch(watch));
                }
                if pmsync::autostart::available() {
                    let mut start = m.autostart;
                    if ui.checkbox(&mut start, tr("Windows를 켤 때 자동으로 시작")).changed() {
                        act.push(Action::Autostart(start));
                    }
                }
                let held = m.held_total();
                if held > 0 {
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if ui.button(tr("올리기")).clicked() {
                            act.push(Action::AllowHeld);
                        }
                        ui.label(t("새 PDF {n}편이 기다립니다", &[("n", &held)]));
                    });
                }
            });
        });

        // A question waiting, as a modal.
        if let Some(ask) = m.asks.front() {
            egui::Modal::new(egui::Id::unique("ask")).show(ui.ctx(), |ui| {
                ui.set_max_width(420.0);
                ui.heading(ask.title());
                ui.label(ask.text());
                ui.add_space(8.0);
                ui.horizontal(|ui| {
                    if ui.button(tr("예")).clicked() {
                        act.push(Action::Answer(true));
                    }
                    if ui.button(tr("아니요")).clicked() {
                        act.push(Action::Answer(false));
                    }
                });
            });
        }
        act
    }

    /// The dialogs of the window's own (adding a source, a warning).
    fn dialogs(&mut self, ctx: &egui::Context) -> Vec<Action> {
        let mut act = Vec::new();
        if let Some(text) = &self.warning {
            let mut close = false;
            egui::Modal::new(egui::Id::unique("warning")).show(ctx, |ui| {
                ui.heading(tr("소스"));
                ui.label(text);
                close = ui.button("OK").clicked();
            });
            if close {
                self.warning = None;
            }
        }
        if let Some(form) = &mut self.folder {
            let (mut ok, mut cancel) = (false, false);
            egui::Modal::new(egui::Id::unique("folder")).show(ctx, |ui| {
                ui.set_width(DIALOG_WIDTH);
                ui.heading(tr("폴더 추가"));
                egui::Grid::new("folder form")
                    .num_columns(2)
                    .show(ui, |ui| {
                        ui.label(tr("동기화할 폴더"));
                        ui.add(
                            egui::TextEdit::singleline(&mut form.path).desired_width(FIELD_WIDTH),
                        );
                        ui.end_row();
                        ui.label(tr("서버에 보일 이름"));
                        ui.add(
                            egui::TextEdit::singleline(&mut form.name).desired_width(FIELD_WIDTH),
                        );
                        ui.end_row();
                    });
                ui.horizontal(|ui| {
                    let ready = !form.path.trim().is_empty() && !form.name.trim().is_empty();
                    ok = ui.add_enabled(ready, egui::Button::new("OK")).clicked();
                    cancel = ui.button(tr("취소")).clicked();
                });
            });
            if ok {
                act.push(Action::AddFolder(
                    form.path.trim().to_owned(),
                    form.name.trim().to_owned(),
                ));
            }
            if ok || cancel {
                self.folder = None;
            }
        }
        if let Some(form) = &mut self.zotero {
            form.poll();
            let (mut ok, mut cancel, mut load) = (false, false, false);
            egui::Modal::new(egui::Id::unique("zotero")).show(ctx, |ui| {
                ui.set_width(DIALOG_WIDTH);
                ui.heading(tr("Zotero 추가"));
                ui.label(tr("User ID와 API 키는 zotero.org/settings/keys 에 있습니다."));
                ui.add_space(4.0);
                let mut account_changed = false;
                egui::Grid::new("zotero form").num_columns(2).show(ui, |ui| {
                    ui.label(tr("이름"));
                    ui.add(egui::TextEdit::singleline(&mut form.name).desired_width(FIELD_WIDTH));
                    ui.end_row();
                    ui.label("User ID");
                    account_changed |= ui
                        .add(
                            egui::TextEdit::singleline(&mut form.library)
                                .id(egui::Id::unique(ZOTERO_ID))
                                .desired_width(FIELD_WIDTH),
                        )
                        .changed();
                    ui.end_row();
                    ui.label(tr("API 키"));
                    account_changed |= ui
                        .add(
                            egui::TextEdit::singleline(&mut form.key)
                                .id(egui::Id::unique(ZOTERO_KEY))
                                .password(true)
                                .desired_width(FIELD_WIDTH),
                        )
                        .changed();
                    ui.end_row();
                    ui.label(tr("데이터 폴더"));
                    ui.horizontal(|ui| {
                        // Never typed in: found where Zotero keeps it, or chosen with
                        // [찾아보기]. (No folder dialog off Windows: typed there.)
                        let browse = !form.found && cfg!(windows);
                        let typed = !form.found && !cfg!(windows);
                        ui.add_enabled(
                            typed,
                            egui::TextEdit::singleline(&mut form.folder)
                                .hint_text(tr("선택: 비우면 서버에 없는 PDF만 Zotero 웹에서 받습니다"))
                                .desired_width(FIELD_WIDTH),
                        );
                        if browse
                            && ui.button(tr("찾아보기")).clicked()
                            && let Some(d) = pick_folder(&tr("Zotero 데이터 폴더"))
                        {
                            form.folder = d;
                        }
                    });
                    ui.end_row();
                    ui.label(tr("컬렉션"));
                    ui.horizontal(|ui| {
                        let can = form.loading.is_none()
                            && !form.library.trim().is_empty()
                            && !form.key.trim().is_empty();
                        load = ui.add_enabled(can, egui::Button::new(tr("컬렉션 불러오기"))).clicked();
                        if form.loading.is_some() {
                            ui.spinner();
                            ui.label(tr("컬렉션을 불러오는 중…"));
                        } else if let Some(tree) = form.tree.as_ref().filter(|t| !t.is_empty()) {
                            if ui.button(tr("전체 선택")).clicked() {
                                zotero::set_ticks(tree, &mut form.ticked, true);
                            }
                            if ui.button(tr("전체 해제")).clicked() {
                                form.ticked.clear();
                            }
                        } else if form.tree.is_none() {
                            ui.weak(tr("불러오지 않고 OK를 누르면 라이브러리 전체를 보냅니다."));
                        }
                    });
                    ui.end_row();
                });
                let folder = form.folder.trim();
                // One found where Zotero keeps it has storage/ (that is how it was found).
                if !form.found
                    && !folder.is_empty()
                    && !std::path::Path::new(folder).join("storage").is_dir()
                {
                    ui.colored_label(
                        ui.visuals().warn_fg_color,
                        tr("이 폴더에는 storage 폴더가 없습니다 — Zotero 데이터 폴더가 맞는지 보세요."),
                    );
                }
                // Another account's collections are not this one's.
                if account_changed {
                    form.tree = None;
                    form.ticked.clear();
                    form.load_error.clear();
                }
                if !form.load_error.is_empty() {
                    ui.colored_label(ui.visuals().warn_fg_color, &form.load_error);
                }
                match &form.tree {
                    Some(tree) if tree.is_empty() => {
                        ui.label(tr("이 라이브러리에는 컬렉션이 없습니다."));
                    }
                    Some(tree) => {
                        egui::Frame::group(ui.style()).show(ui, |ui| {
                            egui::ScrollArea::vertical()
                                .id_salt("zotero collections")
                                // All the height the dialog's other rows leave (a large
                                // library has hundreds), never under 240.
                                .max_height((ui.ctx().content_rect().height() - 350.0).max(240.0))
                                .auto_shrink([false, true])
                                .show(ui, |ui| collection_rows(ui, tree, &mut form.ticked));
                        });
                        // What the ticks send, in words: an item in no collection, or
                        // directly in a part-ticked one, is easily missed.
                        match zotero::choice(tree, &form.ticked) {
                            None => ui.colored_label(
                                ui.visuals().warn_fg_color,
                                tr("컬렉션을 하나 이상 체크하세요."),
                            ),
                            Some(c) if c.is_empty() => {
                                ui.label(tr("라이브러리 전체를 보냅니다. 컬렉션에 들지 않은 항목도 갑니다."))
                            }
                            Some(_) => ui.label(tr(
                                "체크한 컬렉션에 든 항목만 보냅니다. 회색 컬렉션에 바로 든 항목과 컬렉션에 들지 않은 항목은 가지 않습니다.",
                            )),
                        };
                    }
                    None => {}
                }
                ui.add_space(4.0);
                ui.horizontal(|ui| {
                    let ready = [&form.name, &form.library, &form.key]
                        .iter()
                        .all(|s| !s.trim().is_empty())
                        && form.choice().is_some();
                    ok = ui.add_enabled(ready, egui::Button::new("OK")).clicked();
                    cancel = ui.button(tr("취소")).clicked();
                });
            });
            if load {
                form.load(ctx.clone());
            }
            if ok && let Some(choice) = form.choice() {
                let (collections, collection_names) = choice.into_iter().unzip();
                let src = SourceConfig {
                    name: form.name.trim().to_owned(),
                    kind: "zotero".into(),
                    library_id: form.library.trim().to_owned(),
                    api_key: form.key.trim().to_owned(),
                    zotero_dir: form.folder.trim().to_owned(),
                    // Keys, not names: two collections may share a name, and a key outlives
                    // a rename. The names are kept beside them for the table.
                    collections,
                    collection_names,
                    ..SourceConfig::default()
                };
                act.push(Action::AddZotero(Box::new(src)));
            }
            if ok || cancel {
                self.zotero = None;
            }
        }
        act
    }

    fn apply(&mut self, actions: Vec<Action>) {
        for a in actions {
            match a {
                Action::Login => {
                    {
                        let mut m = self.app.model();
                        m.server_text = self.server_text.clone();
                        m.user_text = self.user_text.clone();
                    }
                    self.app.check_login();
                }
                Action::Language(code) => self.app.set_language(&code),
                Action::Update => self.app.start_update(),
                Action::CheckUpdate => self.app.check_update_by_hand(),
                Action::PickFolder => {
                    let path = pick_folder(&tr("동기화할 폴더"));
                    if cfg!(windows) && path.is_none() {
                        continue; // cancelled
                    }
                    let path = path.unwrap_or_default();
                    let name = std::path::Path::new(&path)
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    self.folder = Some(FolderForm { path, name });
                }
                Action::AddFolder(path, name) => {
                    if !std::path::Path::new(&path).is_dir() {
                        self.warning = Some(format!("not a folder: {path}"));
                    } else if let Err(e) = self.app.add_folder(&path, &name) {
                        self.warning = Some(e);
                    }
                }
                Action::AddZotero(src) => {
                    if let Err(e) = self.app.add_source(*src) {
                        self.warning = Some(e);
                    }
                }
                Action::Remove(name) => self.app.ask_remove(&name),
                Action::Sync => self.app.start_sync(None, HashSet::new()),
                Action::Watch(on) => self.app.set_watch(on),
                Action::Autostart(on) => self.app.set_autostart(on),
                Action::AllowHeld => self.app.allow_held(),
                Action::Answer(yes) => self.app.answer(yes),
            }
        }
    }
}

impl eframe::App for Gui {
    /// Every pass, and the only one while the window is hidden: showing it, closing it.
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        // Applied after eframe's own first show (`post_rendering`), in the same frame.
        if std::mem::take(&mut self.start_hidden) && !SHOW.load(Ordering::SeqCst) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
        }
        if SHOW.swap(false, Ordering::SeqCst) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Visible(true));
            ctx.send_viewport_cmd(egui::ViewportCommand::Minimized(false));
            ctx.send_viewport_cmd(egui::ViewportCommand::Focus);
            let login = {
                let mut m = self.app.model();
                m.hidden = false;
                m.server.is_none()
                    && !m.prefs.server.is_empty()
                    && !m.prefs.user_id.is_empty()
                    && !m.busy()
            };
            if login {
                self.app.check_login();
            }
        }
        if ctx.input(|i| i.viewport().close_requested()) && !QUITTING.load(Ordering::SeqCst) {
            let watch = self.app.model().prefs.watch;
            if watch && self.has_tray {
                ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
                ctx.send_viewport_cmd(egui::ViewportCommand::Visible(false));
                self.app.model().hidden = true;
                if !self.told_of_tray {
                    self.told_of_tray = true;
                    notify(&tr(
                        "계속 지켜봅니다. 끝내려면 이 아이콘의 메뉴에서 [끝내기]를 고르세요.",
                    ));
                }
            } else {
                (self.quit)();
            }
        }
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let mut actions = {
            let app = self.app.clone();
            let m = app.model();
            self.draw(ui, &m)
        };
        actions.extend(self.dialogs(ui.ctx()));
        self.apply(actions);
        if self.self_test {
            self.frames += 1;
            let ctx = ui.ctx().clone();
            if self.paste.is_some() {
                // As Ctrl+V does, from the OS clipboard, into one field and then the other.
                match self.frames {
                    8 => ctx.memory_mut(|m| m.request_focus(egui::Id::unique(ZOTERO_ID))),
                    18 => ctx.memory_mut(|m| m.request_focus(egui::Id::unique(ZOTERO_KEY))),
                    12 | 22 => ctx.send_viewport_cmd(egui::ViewportCommand::RequestPaste),
                    _ => {}
                }
            }
            match &self.shot {
                // A few passes first, so the fonts are laid out and the login answered.
                Some(path) if self.frames == self.shot_at => {
                    let (path, done, wake) = (path.clone(), self.shot_done.clone(), ctx.clone());
                    ctx.send_viewport_cmd(egui::ViewportCommand::Screenshot(
                        egui::ScreenshotCallback::new(move |image| {
                            let rgba: Vec<u8> =
                                image.pixels().iter().flat_map(|c| c.to_array()).collect();
                            let [w, h] = image.resolution();
                            if let Err(e) =
                                std::fs::write(&path, png::encode(w as u32, h as u32, &rgba))
                            {
                                eprintln!("PaperMeisterSync: screenshot: {e}");
                            }
                            done.store(true, Ordering::SeqCst);
                            wake.request_repaint();
                        }),
                    ));
                }
                Some(_) if !self.shot_done.load(Ordering::SeqCst) => {
                    std::thread::sleep(std::time::Duration::from_millis(20));
                    ctx.request_repaint();
                }
                _ => {
                    if let (Some(text), Some(form)) = (&self.paste, &self.zotero)
                        && (form.library != *text || form.key != *text)
                    {
                        eprintln!(
                            "PaperMeisterSync: paste: wanted {text:?}, got {:?} and {:?}",
                            form.library, form.key
                        );
                        std::process::exit(3);
                    }
                    ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                }
            }
        }
    }
}

#[cfg(windows)]
static TRAY: std::sync::OnceLock<tray::Tray> = std::sync::OnceLock::new();

fn notify(text: &str) {
    #[cfg(windows)]
    if let Some(t) = TRAY.get() {
        t.notify(text);
    }
    #[cfg(not(windows))]
    let _ = text;
}

/// End now: the icon away first, or it stays in the tray until the mouse passes over it.
fn quit_now() -> ! {
    QUITTING.store(true, Ordering::SeqCst);
    #[cfg(windows)]
    if let Some(t) = TRAY.get() {
        t.remove();
    }
    // An upload under way is not lost: its file is not in the record of what was sent, so it
    // goes next time.
    std::process::exit(0)
}

/// Said where it can be seen: a message box on Windows (the program has no console).
fn tell_and_stop(text: &str) -> ExitCode {
    eprintln!("PaperMeisterSync: {text}");
    #[cfg(windows)]
    message_box(text);
    ExitCode::from(2)
}

#[cfg(windows)]
fn message_box(text: &str) {
    #[link(name = "user32")]
    unsafe extern "system" {
        fn MessageBoxW(
            hwnd: *mut std::ffi::c_void,
            text: *const u16,
            caption: *const u16,
            kind: u32,
        ) -> i32;
    }
    let wide = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
    let (text, caption) = (wide(text), wide("PaperMeister Sync"));
    // SAFETY: two NUL-terminated UTF-16 strings that outlive the call; no owner window.
    unsafe {
        MessageBoxW(
            std::ptr::null_mut(),
            text.as_ptr(),
            caption.as_ptr(),
            0x10, /* MB_ICONERROR */
        );
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (self_test, background) = (
        args.iter().any(|a| a == "--self-test"),
        args.iter().any(|a| a == "--background"),
    );
    if args.iter().any(|a| a == "--version") {
        println!("{}", pmsync::version_line());
        return ExitCode::SUCCESS;
    }
    // The self-test can open a dialog first, for its screenshot: folder | zotero | browse |
    // paste (needs PMSYNC_SELF_TEST_PASTE, the text the OS clipboard holds, and a screenshot).
    let dialog = std::env::var("PMSYNC_SELF_TEST_DIALOG").unwrap_or_default();
    let fonts = pmsync::fonts::ui_fonts();
    if fonts.text.is_empty() {
        return tell_and_stop(
            "No usable font was found on this computer (Malgun Gothic, Segoe UI, Arial or Tahoma).",
        );
    }
    let held = if self_test {
        None
    } else {
        match single::claim(&config::config_dir()) {
            single::Start::Other => return ExitCode::SUCCESS,
            single::Start::First(held) => held,
        }
    };
    let defs = definitions(&fonts);
    drop(fonts);
    let prefs = config::load().unwrap_or_default();
    let has_tray = cfg!(windows) && !self_test;
    let hidden = background && prefs.watch && has_tray;
    let size = 64;
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title(format!("PaperMeister Sync {}", pmsync::VERSION))
            .with_inner_size([780.0, 680.0])
            .with_visible(!hidden)
            .with_icon(egui::IconData {
                rgba: icon::rgba(size),
                width: size,
                height: size,
            }),
        ..Default::default()
    };
    let result = eframe::run_native(
        "PaperMeister Sync",
        options,
        Box::new(move |cc| {
            cc.egui_ctx.set_fonts(defs);
            let ctx = cc.egui_ctx.clone();
            let show = {
                let ctx = ctx.clone();
                move || {
                    SHOW.store(true, Ordering::SeqCst);
                    ctx.request_repaint();
                }
            };
            let quit: Arc<dyn Fn() + Send + Sync> = Arc::new(|| quit_now());
            let hooks = Hooks::new(
                Box::new(notify),
                Box::new({
                    let ctx = ctx.clone();
                    move || ctx.request_repaint()
                }),
                Box::new({
                    let quit = quit.clone();
                    move || quit()
                }),
            );
            let watcher = Watcher::new(
                config::data_dir().join("hashes.sqlite3"),
                pmsync::watch::MAX_NEW,
                pmsync::watch::FOLDER_EVERY,
            );
            let app = App::start(hooks, Box::new(watcher), hidden);
            #[cfg(windows)]
            if has_tray {
                let (app, show) = (app.clone(), show.clone());
                if let Some(t) = tray::Tray::start(move |event| match event {
                    tray::Event::Open => show(),
                    tray::Event::Sync => app.start_sync(None, HashSet::new()),
                    tray::Event::Quit => quit_now(),
                    tray::Event::SessionEnding => QUITTING.store(true, Ordering::SeqCst),
                    tray::Event::SessionEnd => std::process::exit(0),
                }) {
                    let _ = TRAY.set(t);
                }
            }
            single::listen(held, show);
            // The picture shows the update row too, which only an installed copy has.
            if self_test {
                app.model().updates = true;
            }
            let (server_text, user_text) = {
                let m = app.model();
                (m.server_text.clone(), m.user_text.clone())
            };
            Ok(Box::new(Gui {
                app,
                self_test,
                paste: std::env::var("PMSYNC_SELF_TEST_PASTE")
                    .ok()
                    .filter(|_| self_test && dialog == "paste"),
                frames: 0,
                shot_at: std::env::var("PMSYNC_SELF_TEST_FRAMES")
                    .ok()
                    .and_then(|n| n.parse().ok())
                    .unwrap_or(30),
                shot: std::env::var_os("PMSYNC_SCREENSHOT")
                    .filter(|_| self_test)
                    .map(Into::into),
                shot_done: Arc::new(AtomicBool::new(false)),
                has_tray: has_tray && cfg!(windows),
                told_of_tray: false,
                start_hidden: hidden,
                server_text,
                user_text,
                selected: None,
                folder: (self_test && dialog == "folder").then(|| FolderForm {
                    path: r"C:\Users\someone\Documents\Papers\Trilobites of Korea".into(),
                    name: "Trilobites of Korea".into(),
                }),
                zotero: match dialog.as_str() {
                    _ if !self_test => None,
                    "zotero" => Some(sample_zotero_form()),
                    // Zotero's folder not where Zotero keeps it: [찾아보기], nothing loaded yet.
                    "browse" | "paste" => Some(ZoteroForm {
                        found: false,
                        folder: String::new(),
                        ..ZoteroForm::default()
                    }),
                    _ => None,
                },
                warning: None,
                quit,
            }))
        }),
    );
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => tell_and_stop(&format!("the window could not open: {err}")),
    }
}
