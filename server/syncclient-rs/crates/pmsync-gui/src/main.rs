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
mod theme;
#[cfg(windows)]
mod tray;

use std::collections::{BTreeSet, HashSet};
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use eframe::egui;
use pmsync::app::{self, App, Hooks, Model, Tone};
use pmsync::config::{self, SourceConfig};
use pmsync::fonts::{FontFile, UiFonts};
use pmsync::i18n::{self, t, tr};
use pmsync::sources::zotero::{self, CollectionNode, Tick};
use pmsync::watch::Watcher;
use theme::Sign;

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
    let strong: Vec<String> = fonts.strong.iter().map(|f| f.name.clone()).collect();
    let mono: Vec<String> = fonts.mono.iter().map(|f| f.name.clone()).collect();
    for f in (fonts.text.iter())
        .chain(&fonts.strong)
        .chain(&fonts.mono)
        .chain(&fonts.symbols)
    {
        defs.font_data.insert(f.name.clone(), font_data(f));
    }
    defs.families.insert(
        egui::FontFamily::Proportional,
        [text.clone(), symbols.clone()].concat(),
    );
    defs.families.insert(
        egui::FontFamily::Name(theme::STRONG.into()),
        [strong, text.clone(), symbols.clone()].concat(),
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
/// The column of words before a dialog's fields.
const LABEL_WIDTH: f32 = 128.0;

/// A dialog, with the window's ground and room at its edges.
fn modal(ctx: &egui::Context, name: &str) -> egui::Modal {
    let style = ctx.global_style();
    let frame = egui::Frame::window(&style).inner_margin(24);
    egui::Modal::new(egui::Id::unique(name)).frame(frame)
}

/// The dialog's width in this window, and its fields'.
fn dialog_widths(ctx: &egui::Context) -> (f32, f32) {
    let wide = DIALOG_WIDTH.min(ctx.content_rect().width() - 84.0);
    (wide, wide - LABEL_WIDTH - 8.0)
}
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
    ui.spacing_mut().interact_size.y = 22.0; // a list to look through, not buttons
    ui.spacing_mut().item_spacing.y = 2.0;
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
    /// The address and the ID are being changed.
    editing: bool,
    /// The last pass saw a login being checked.
    checking: bool,
    /// The record of what happened is open, not only its last line.
    log_open: bool,
    /// The list of the files that could not be sent is open.
    listing: bool,
    /// The self-test's `PMSYNC_SELF_TEST_STATE`: the state its picture shows.
    state: Option<String>,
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

/// The top: how things stand, in words on the colour of it; an upload fills it.
fn state_field(ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
    let p = theme::of(ui);
    let o = m.overview();
    let color = match o.tone {
        Tone::Setup | Tone::Busy | Tone::Good => p.blue,
        Tone::Waiting => p.waiting,
        Tone::Trouble => p.trouble,
    };
    let white = egui::Color32::WHITE;
    let behind = ui.painter().add(egui::Shape::Noop);
    let inside = egui::Frame::NONE
        .inner_margin(egui::Margin::symmetric(24, 18))
        .show(ui, |ui| {
            // The button first: what is left is the words'.
            let retry = matches!(
                m.login,
                app::Login::Unreachable(_) | app::Login::ServerError(_)
            );
            let words = if retry {
                tr("다시 연결")
            } else {
                tr("지금 동기화")
            };
            let label = ui
                .painter()
                .layout_no_wrap(words.clone(), theme::strong(15.0), color);
            let button = egui::vec2(label.size().x + 36.0, 40.0);
            let (icon, gap) = (30.0, 16.0);
            let wide = ui.available_width() - icon - gap - button.x - gap;
            let head = theme::one_line(ui, &o.head, theme::strong(22.0), white, wide);
            let detail = theme::lines(
                ui,
                &o.detail,
                egui::FontId::proportional(14.0),
                white,
                wide,
                2,
            );
            // Always room for one line and two under it, and the words always from the same
            // place: the second line comes and goes with a file's name, and the window must not
            // jump with it. More than two lines are cut; the mouse on it shows them all.
            let room = |text: &str, font| {
                ui.painter()
                    .layout_no_wrap(text.to_owned(), font, white)
                    .size()
                    .y
            };
            let first = room("가A", theme::strong(22.0));
            let said = first + 4.0 + room("가A\n가A", egui::FontId::proportional(14.0));
            let (rect, r) = ui
                .allocate_exact_size(egui::vec2(ui.available_width(), said), egui::Sense::hover());
            r.widget_info(|| {
                egui::WidgetInfo::labeled(
                    egui::Role::Label,
                    true,
                    format!("{}. {}", o.head, o.detail),
                )
            });
            if head.elided || detail.elided {
                r.on_hover_text(format!("{}\n{}", o.head, o.detail));
            }
            let top = rect.top();
            let mark = egui::Rect::from_min_size(
                egui::pos2(rect.left(), top + (first - icon) / 2.0),
                egui::Vec2::splat(icon),
            );
            match o.tone {
                Tone::Busy => {
                    ui.put(mark, egui::Spinner::new().size(icon - 4.0).color(white));
                }
                Tone::Setup => {
                    let sign = if m.server.is_some() {
                        Sign::Folder
                    } else {
                        Sign::Plug
                    };
                    theme::sign(ui.painter(), mark, sign, white);
                }
                Tone::Good => theme::sign(ui.painter(), mark, Sign::Check, white),
                Tone::Waiting => theme::sign(ui.painter(), mark, Sign::Clock, white),
                Tone::Trouble => theme::sign(ui.painter(), mark, Sign::Alert, white),
            }
            let x = rect.left() + icon + gap;
            let below = top + first + 4.0;
            ui.painter().galley(egui::pos2(x, top), head, white);
            ui.painter().galley(egui::pos2(x, below), detail, white);
            let place = egui::Rect::from_min_size(
                egui::pos2(rect.right() - button.x, rect.center().y - button.y / 2.0),
                button,
            );
            // Centred: a button wider than its words puts them where the layout does.
            let layout = egui::Layout::centered_and_justified(egui::Direction::LeftToRight);
            ui.scope_builder(
                egui::UiBuilder::new().max_rect(place).layout(layout),
                |ui| {
                    let text = egui::RichText::new(words)
                        .font(theme::strong(15.0))
                        .color(color);
                    let b = egui::Button::new(text)
                        .fill(white)
                        .stroke(egui::Stroke::NONE)
                        .corner_radius(8)
                        .min_size(button);
                    let mut b = ui.add_enabled(retry || m.can_sync(), b);
                    if b.has_focus() {
                        let ring = egui::Stroke::new(2.0, white);
                        ui.painter().rect_stroke(
                            b.rect.expand(4.0),
                            11.0,
                            ring,
                            egui::StrokeKind::Inside,
                        );
                    }
                    if let Some(why) = m.sync_blocked() {
                        b = b.on_disabled_hover_text(why);
                    }
                    if b.clicked() {
                        act.push(if retry { Action::Login } else { Action::Sync });
                    }
                },
            );
        });
    let all = inside.response.rect;
    let mut shapes = vec![egui::Shape::rect_filled(all, 0.0, color)];
    if let Some(part) = o.part {
        let part = ui
            .ctx()
            .animate_value_with_time(egui::Id::unique("upload part"), part, 0.3);
        let done = all.with_max_x(egui::lerp(all.left()..=all.right(), part));
        shapes.push(egui::Shape::rect_filled(done, 0.0, p.filled));
    }
    ui.painter().set(behind, egui::Shape::Vec(shapes));
}

/// Something that wants an answer now: words, wrapping, and the button that answers. True
/// when it was pressed.
fn notice(ui: &mut egui::Ui, words: &str, button: String, enabled: bool) -> bool {
    let p = theme::of(ui);
    let mut pressed = false;
    egui::Frame::NONE
        .fill(p.tint)
        .corner_radius(8)
        .inner_margin(egui::Margin::symmetric(16, 10))
        .show(ui, |ui| {
            let white = egui::Color32::WHITE;
            let size = ui
                .painter()
                .layout_no_wrap(button.clone(), theme::strong(14.0), white)
                .size();
            let right = size.x + 2.0 * ui.spacing().button_padding.x + 2.0;
            let all = ui.available_width();
            let words = theme::lines(
                ui,
                words,
                egui::FontId::proportional(14.0),
                p.ink,
                all - right - 16.0,
                4,
            );
            let (rect, _) = ui.allocate_exact_size(
                egui::vec2(all, words.size().y.max(32.0)),
                egui::Sense::hover(),
            );
            let at = egui::pos2(rect.left(), rect.center().y - words.size().y / 2.0);
            ui.painter().galley(at, words, p.ink);
            let place = rect.with_min_x(rect.right() - right);
            let layout = egui::Layout::right_to_left(egui::Align::Center);
            ui.scope_builder(
                egui::UiBuilder::new().max_rect(place).layout(layout),
                |ui| {
                    pressed = theme::main_button(ui, enabled, button).clicked();
                },
            );
        });
    pressed
}

fn offer(ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
    if m.offer.is_some() && notice(ui, &m.offer_line(), tr("업데이트"), !m.updating) {
        act.push(Action::Update);
    }
}

fn held(ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
    let n = m.held_total();
    if n > 0
        && notice(
            ui,
            &t("새 PDF {n}편이 기다립니다", &[("n", &n)]),
            tr("올리기"),
            true,
        )
    {
        act.push(Action::AllowHeld);
    }
}

/// What waits for a sync, file by file.
fn changes(ui: &mut egui::Ui, m: &Model) {
    let rows = m.change_rows();
    if rows.is_empty() {
        return;
    }
    let p = theme::of(ui);
    ui.heading(tr("반영을 기다리는 변경"));
    ui.label(
        egui::RichText::new(tr(
            "없어진 파일은 서버의 이 소스에서도 빠지고, 내용이 바뀐 파일은 새 문서로 처리합니다.",
        ))
        .color(p.muted),
    );
    egui::ScrollArea::vertical()
        .id_salt("changes")
        .max_height(150.0)
        .auto_shrink([false, true])
        .show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            let small = egui::TextStyle::Small.resolve(ui.style());
            let body = egui::TextStyle::Body.resolve(ui.style());
            for (source, c) in rows {
                let (rect, r) = ui.allocate_exact_size(
                    egui::vec2(ui.available_width(), 26.0),
                    egui::Sense::hover(),
                );
                let put = |x: f32, g: Arc<egui::Galley>| {
                    ui.painter().galley(
                        egui::pos2(x, rect.center().y - g.size().y / 2.0),
                        g,
                        p.ink,
                    );
                };
                put(
                    rect.left(),
                    theme::one_line(
                        ui,
                        &app::change_label(c.kind),
                        theme::strong(12.5),
                        p.ink,
                        84.0,
                    ),
                );
                let from = theme::one_line(ui, source, small.clone(), p.muted, 120.0);
                let wide = rect.width() - 92.0 - from.size().x - 16.0;
                put(rect.right() - from.size().x, from);
                let name = if c.to.is_empty() {
                    c.name.clone()
                } else {
                    format!("{} → {}", c.name, c.to)
                };
                put(
                    rect.left() + 92.0,
                    theme::middle(ui, &name, body.clone(), p.ink, wide),
                );
                r.on_hover_text(name);
            }
        });
    ui.add_space(12.0);
}

fn source_row(ui: &mut egui::Ui, m: &Model, s: &SourceConfig, line: bool, act: &mut Vec<Action>) {
    let p = theme::of(ui);
    let (rect, _) =
        ui.allocate_exact_size(egui::vec2(ui.available_width(), 64.0), egui::Sense::hover());
    if line {
        let edge = egui::Stroke::new(1.0, p.line);
        ui.painter().hline(rect.x_range(), rect.top(), edge);
    }
    let icon = egui::Rect::from_center_size(
        egui::pos2(rect.left() + 28.0, rect.center().y),
        egui::Vec2::splat(22.0),
    );
    let sign = if s.kind == "zotero" {
        Sign::Library
    } else {
        Sign::Folder
    };
    theme::sign(ui.painter(), icon, sign, p.muted);

    // [빼기] at the right; then when, and how many; the name and the place take the rest.
    let label = tr("빼기");
    let gone = egui::Rect::from_min_max(egui::pos2(rect.right() - 84.0, rect.top()), rect.max);
    ui.scope_builder(
        egui::UiBuilder::new()
            .max_rect(gone)
            .layout(egui::Layout::centered_and_justified(
                egui::Direction::LeftToRight,
            )),
        |ui| {
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                ui.add_space(8.0);
                let b = theme::quiet_button(ui, label);
                b.widget_info(|| {
                    egui::WidgetInfo::labeled(
                        egui::Role::Button,
                        true,
                        format!("{}: {}", tr("빼기"), s.name),
                    )
                });
                if b.clicked() {
                    act.push(Action::Remove(s.name.clone()));
                }
            });
        },
    );
    let small = egui::TextStyle::Small.resolve(ui.style());
    let at = s
        .server_id
        .and_then(|id| m.last_sync.get(&id))
        .filter(|at| !at.is_empty());
    let when = match at {
        Some(at) => t("{time} 동기화", &[("time", &app::short_time(Some(at)))]),
        None if s.server_id.is_some() => String::new(), // not asked yet
        None => tr("아직 보내지 않음"),
    };
    let many = match s.server_id.and_then(|id| m.counts.get(&id)) {
        Some((there, all)) if there == all => t("PDF {n}개", &[("n", &app::grouped(*all))]),
        Some((there, all)) => t(
            "PDF {all}개 중 {n}개",
            &[("all", &app::grouped(*all)), ("n", &app::grouped(*there))],
        ),
        None => String::new(),
    };
    let right = gone.left() - 4.0;
    let (y1, y2) = (rect.top() + 13.0, rect.top() + 35.0);
    let mut edge = right;
    for (text, y, color) in [(many, y1, p.ink), (when, y2, p.muted)] {
        let g = theme::one_line(ui, &text, small.clone(), color, 170.0);
        edge = edge.min(right - g.size().x);
        ui.painter()
            .galley(egui::pos2(right - g.size().x, y + 1.0), g, color);
    }
    let left = rect.left() + 56.0;
    let wide = edge - left - 20.0;
    let name = theme::one_line(ui, &s.name, theme::strong(14.5), p.ink, wide);
    ui.painter().galley(egui::pos2(left, y1 - 1.0), name, p.ink);
    let (place, color, full) = match m.trouble.get(&s.name) {
        Some(why) => (
            theme::one_line(ui, why, small, p.trouble_ink, wide),
            p.trouble_ink,
            why.clone(),
        ),
        None if s.kind == "zotero" => (
            theme::one_line(ui, &app::describe_short(s), small, p.muted, wide),
            p.muted,
            app::describe(s),
        ),
        None => (
            theme::middle(ui, &app::describe(s), small, p.muted, wide),
            p.muted,
            app::describe(s),
        ),
    };
    let over = egui::Rect::from_min_size(egui::pos2(left, y1), egui::vec2(wide.max(0.0), 40.0));
    ui.painter()
        .galley(egui::pos2(left, y2 + 1.0), place, color);
    ui.interact(
        over,
        ui.scope_id().with(("source", &s.name)),
        egui::Sense::hover(),
    )
    .on_hover_text(full);
}

/// Watching for new PDFs, and the start with Windows.
fn watching(ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
    let watch_label = tr("새 PDF 지켜보기");
    setting(
        ui,
        &watch_label,
        &tr(
            "새 PDF가 들어오면 저절로 올립니다. 지우거나 바꾼 것은 [지금 동기화]를 눌러야 반영합니다.",
        ),
        |ui| {
            let mut on = m.prefs.watch;
            if theme::switch(ui, &mut on, &watch_label).changed() {
                act.push(Action::Watch(on));
            }
        },
    );
    if pmsync::autostart::available() {
        let label = tr("Windows를 켤 때 자동으로 시작");
        let what = tr("지켜보는 중이면 창을 띄우지 않고 트레이에서 시작합니다.");
        setting(ui, &label, &what, |ui| {
            let mut on = m.autostart;
            if theme::switch(ui, &mut on, &label).changed() {
                act.push(Action::Autostart(on));
            }
        });
    }
}

/// A setting: what it is, a line about it, and its control at the right.
fn setting(ui: &mut egui::Ui, title: &str, what: &str, control: impl FnOnce(&mut egui::Ui)) {
    let p = theme::of(ui);
    let small = egui::TextStyle::Small.resolve(ui.style());
    let wide = ui.available_width() - 170.0;
    let head = theme::lines(ui, title, egui::FontId::proportional(14.0), p.ink, wide, 2);
    let below = theme::lines(ui, what, small, p.muted, wide, 3);
    let said = head.size().y
        + if what.is_empty() {
            0.0
        } else {
            2.0 + below.size().y
        };
    let (rect, _) = ui.allocate_exact_size(
        egui::vec2(ui.available_width(), (said + 20.0).max(48.0)),
        egui::Sense::hover(),
    );
    ui.painter().hline(
        rect.x_range(),
        rect.bottom(),
        egui::Stroke::new(1.0, p.line),
    );
    let top = rect.center().y - said / 2.0;
    let next = top + head.size().y + 2.0;
    ui.painter()
        .galley(egui::pos2(rect.left(), top), head, p.ink);
    ui.painter()
        .galley(egui::pos2(rect.left(), next), below, p.muted);
    let place = egui::Rect::from_min_max(egui::pos2(rect.right() - 160.0, rect.top()), rect.max);
    let layout = egui::Layout::right_to_left(egui::Align::Center);
    ui.scope_builder(
        egui::UiBuilder::new().max_rect(place).layout(layout),
        control,
    );
}

/// Every file that could not be sent, and why. True when it is to be closed.
fn problem_list(ctx: &egui::Context, m: &Model) -> bool {
    let rows = m.problem_rows();
    let mut close = rows.is_empty();
    let shown = modal(ctx, "problems").show(ctx, |ui| {
        let wide = 680f32.min(ctx.content_rect().width() - 84.0);
        ui.set_width(wide);
        let p = theme::of(ui);
        ui.heading(t("보내지 못한 파일 {n}개", &[("n", &rows.len())]));
        ui.label(tr(
            "파일을 고치면 지켜보는 동안에는 저절로, 아니면 다음 동기화 때 보냅니다. PDF가 아닌 파일은 바뀔 때까지 다시 보내지 않습니다.",
        ));
        let small = egui::TextStyle::Small.resolve(ui.style());
        let body = egui::TextStyle::Body.resolve(ui.style());
        egui::Frame::NONE
            .fill(p.surface)
            .stroke(egui::Stroke::new(1.0, p.line))
            .corner_radius(8)
            .inner_margin(egui::Margin::symmetric(12, 4))
            .show(ui, |ui| {
                ui.spacing_mut().item_spacing.y = 0.0;
                egui::ScrollArea::vertical()
                    .max_height((ctx.content_rect().height() - 270.0).max(110.0))
                    .auto_shrink([false, true])
                    .show_rows(ui, 48.0, rows.len(), |ui, range| {
                        for (source, bad) in &rows[range] {
                            let zotero = m.prefs.source(source).is_some_and(|s| s.kind == "zotero");
                            let words = if zotero { tr("Zotero에서 보기") } else { tr("폴더 열기") };
                            let button = ui.painter().layout_no_wrap(words.clone(), body.clone(), p.ink).size().x
                                + 2.0 * ui.spacing().button_padding.x
                                + 4.0;
                            let (rect, r) = ui.allocate_exact_size(
                                egui::vec2(ui.available_width(), 48.0),
                                egui::Sense::hover(),
                            );
                            let wide = rect.width() - button - 12.0;
                            let why = format!("{source}: {}", app::problem_text(bad));
                            let name = theme::middle(ui, &bad.name, body.clone(), p.ink, wide);
                            let line = theme::one_line(ui, &why, small.clone(), p.muted, wide);
                            ui.painter().galley(rect.min + egui::vec2(0.0, 5.0), name, p.ink);
                            ui.painter().galley(rect.min + egui::vec2(0.0, 26.0), line, p.muted);
                            r.on_hover_text(format!("{}\n{why}", bad.name));
                            let place = rect.with_min_x(rect.right() - button);
                            let layout = egui::Layout::right_to_left(egui::Align::Center);
                            ui.scope_builder(egui::UiBuilder::new().max_rect(place).layout(layout), |ui| {
                                if theme::quiet_button(ui, words).clicked() {
                                    show_file(m, source, bad, zotero);
                                }
                            });
                        }
                    });
            });
        ui.add_space(8.0);
        ui.horizontal(|ui| {
            close |= theme::main_button(ui, true, tr("닫기")).clicked();
            if ui.button(tr("목록 복사")).clicked() {
                let lines: Vec<String> = (rows.iter())
                    .map(|(source, bad)| format!("{source}\t{}\t{}", bad.name, app::problem_text(bad)))
                    .collect();
                ui.ctx().copy_text(lines.join("\r\n"));
            }
        });
    });
    close || shown.should_close()
}

/// The file where it lives: its item in Zotero, or its folder.
fn show_file(m: &Model, source: &str, bad: &pmsync::problems::Problem, zotero: bool) {
    if zotero {
        // A key goes into an address: only what Zotero's keys are made of.
        if bad.item.chars().all(|c| c.is_ascii_alphanumeric()) {
            open(&format!("zotero://select/library/items/{}", bad.item));
        }
    } else if let Some(s) = m.prefs.source(source) {
        let file = std::path::Path::new(&s.path).join(&bad.name);
        if let Some(dir) = file.parent().filter(|d| d.is_dir()) {
            open(&dir.display().to_string());
        }
    }
}

/// Have the OS open an address or a folder with the program it uses for it.
fn open(what: &str) {
    #[cfg(windows)]
    {
        #[link(name = "shell32")]
        unsafe extern "system" {
            fn ShellExecuteW(
                hwnd: *mut std::ffi::c_void,
                verb: *const u16,
                file: *const u16,
                parameters: *const u16,
                folder: *const u16,
                show: i32,
            ) -> isize;
        }
        let wide = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
        let (verb, what, none) = (wide("open"), wide(what), std::ptr::null());
        // SAFETY: NUL-ended UTF-16 strings that outlive the call; the rest may be null.
        unsafe {
            ShellExecuteW(
                std::ptr::null_mut(),
                verb.as_ptr(),
                what.as_ptr(),
                none,
                none,
                1,
            );
        }
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("xdg-open").arg(what).spawn();
    }
}

/// The self-test's window size, `PMSYNC_SELF_TEST_SIZE=520x480`.
fn self_test_size() -> Option<[f32; 2]> {
    let size = std::env::var("PMSYNC_SELF_TEST_SIZE").ok()?;
    let (w, h) = size.split_once('x')?;
    Some([w.parse().ok()?, h.parse().ok()?])
}

/// Put the model in the state the self-test's picture is to show.
fn pose(m: &mut Model, state: &str) {
    let src = |name: &str, kind: &str, place: &str, id: i64| SourceConfig {
        name: name.into(),
        kind: kind.into(),
        path: if kind == "zotero" {
            String::new()
        } else {
            place.into()
        },
        library_id: if kind == "zotero" {
            place.into()
        } else {
            String::new()
        },
        server_id: Some(id),
        ..SourceConfig::default()
    };
    m.prefs.server = "http://172.16.116.98/PaperMeister".into();
    m.prefs.user_id = "jikhanjung".into();
    m.prefs.watch = true;
    m.server = Some(pmsync::client::Server::new(&m.prefs.server, "jikhanjung"));
    m.login = app::Login::Ok {
        user: "jikhanjung".into(),
        version: "0.32.2".into(),
    };
    m.prefs.sources = vec![
        src(
            "diatom",
            "directory",
            r"C:\Users\Jikhan Jung\Documents\Papers\Microfossils\Antarctic diatoms\diatom",
            1,
        ),
        src("도감", "directory", r"D:\도감", 2),
        src("Zotero", "zotero", "6518039", 3),
    ];
    let at = |s: &str| format!("2026-12-23T{s}:00+00:00");
    m.last_sync = [(1, at("01:12")), (2, at("01:12")), (3, at("01:13"))].into();
    m.counts = [(1, (1, 1)), (2, (8, 8)), (3, (3120, 3120))].into();
    m.updates = true;
    m.autostart = true;
    m.log = vec![
        "동기화 시작 10:12:03".into(),
        "— Zotero".into(),
        "  항목 3120 (+2 ~0 -0), 올림 2 (8.4 MB)".into(),
        "12-23 10:40 도감: 새 PDF 1편을 보냈습니다 (올림 1, 12.0 MB)".into(),
    ];
    match state {
        "setup" => {
            m.prefs.user_id.clear();
            m.prefs.sources.clear();
            m.server = None;
            m.login = app::Login::None;
            m.log.clear();
        }
        "empty" => {
            m.prefs.sources.clear();
            m.log.clear();
        }
        "sync" => {
            m.syncing = true;
            m.progress = Some((3, 8));
            m.status = "Zotero: 올림 3 / 8 · 24.1 MB · 6.2 MB/s · 남은 시간 약 0:07".into();
        }
        "problems" | "list" => {
            let bad = |n: usize, kind: &str, name: &str| pmsync::problems::Problem {
                item: format!("ITEM{n:04}"),
                key: String::new(),
                name: name.into(),
                kind: kind.into(),
                why: "503: down for a moment".into(),
                mark: String::new(),
            };
            let mut list = vec![
                bad(0, "empty", "Anderson 1975 Diatom stratigraphy.pdf"),
                bad(
                    1,
                    "failed",
                    "Barron 1985 Miocene to Holocene planktic diatoms.pdf",
                ),
            ];
            list.extend((2..70).map(|n| {
                bad(
                    n,
                    "html",
                    &format!(
                        "Gersonde {} Cenozoic diatoms of the Southern Ocean, part {n}.pdf",
                        1950 + n
                    ),
                )
            }));
            m.problems = [
                ("Zotero".to_owned(), list),
                ("도감".to_owned(), vec![bad(0, "other", "scan/표지.pdf")]),
            ]
            .into();
        }
        // A name too long for the two lines there are.
        "hash" => {
            m.syncing = true;
            let name =
                "Hustedt 1930 Die Kieselalgen Deutschlands Österreichs und der Schweiz ".repeat(4);
            m.status = format!("Zotero: 해시 계산 412 — {name}.pdf (48.2 MB)");
        }
        "waiting" => {
            let c = |kind, name: &str, to: &str| pmsync::watch::Change {
                kind,
                name: name.into(),
                to: to.into(),
            };
            m.changes = [(
                "diatom".to_owned(),
                vec![
                    c("gone", "old/Hustedt 1930.pdf", ""),
                    c("moved", "Medlin.pdf", "reviews/Medlin 2016.pdf"),
                    c("edited", "notes.pdf", ""),
                ],
            )]
            .into();
            m.held = [("도감".to_owned(), 340)].into();
            m.offer = Some(pmsync::update::Offer {
                version: "0.8.0".into(),
                size: 1,
                sha256: String::new(),
            });
        }
        "trouble" => {
            m.trouble = [(
                "도감".to_owned(),
                "폴더를 열 수 없습니다: D:\\도감".to_owned(),
            )]
            .into();
            m.counts.insert(3, (3110, 3120));
        }
        "away" => {
            m.server = None;
            m.login = app::Login::Unreachable("ConnectionError".into());
        }
        _ => {}
    }
}

impl Gui {
    fn draw(&mut self, ui: &mut egui::Ui, m: &Model) -> Vec<Action> {
        let mut act = Vec::new();
        if matches!(m.login, app::Login::Ok { .. }) && self.checking {
            self.editing = false;
        }
        self.checking = m.login == app::Login::Checking;
        egui::Panel::top("state")
            .frame(egui::Frame::NONE)
            .show_separator_line(false)
            .show(ui, |ui| state_field(ui, m, &mut act));
        self.log(ui, m);
        egui::CentralPanel::default()
            .frame(egui::Frame::NONE.fill(theme::of(ui).ground))
            .show(ui, |ui| {
                egui::ScrollArea::vertical()
                    .auto_shrink(false)
                    .show(ui, |ui| {
                        let side = ((ui.available_width() - 920.0) / 2.0).max(24.0) as i8;
                        egui::Frame::NONE
                            .inner_margin(egui::Margin::symmetric(side, 20))
                            .show(ui, |ui| {
                                ui.spacing_mut().item_spacing.y = 12.0;
                                self.connection_form(ui, m, &mut act);
                                offer(ui, m, &mut act);
                                held(ui, m, &mut act);
                                let bad = m.problem_rows().len();
                                if bad > 0
                                    && notice(
                                        ui,
                                        &t("보내지 못한 파일 {n}개", &[("n", &bad)]),
                                        tr("목록 보기"),
                                        true,
                                    )
                                {
                                    self.listing = true;
                                }
                                changes(ui, m);
                                // Before the first connection there is one thing to do.
                                if m.server.is_some() || !m.prefs.sources.is_empty() {
                                    self.sources(ui, m, &mut act);
                                    ui.add_space(12.0);
                                }
                                self.settings(ui, m, &mut act);
                            });
                    });
            });

        if self.listing {
            self.listing = !problem_list(ui.ctx(), m);
        }

        // A question waiting, as a modal.
        if let Some(ask) = m.asks.front() {
            modal(ui.ctx(), "ask").show(ui.ctx(), |ui| {
                ui.set_width(400.0);
                ui.heading(ask.title());
                ui.label(ask.text());
                ui.add_space(8.0);
                ui.horizontal(|ui| {
                    if theme::main_button(ui, true, tr("예")).clicked() {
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

    /// The address and the ID: in the middle of things until they are right, and again when
    /// they are being changed.
    fn connection_form(&mut self, ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
        use app::Login;
        let checking = m.login == Login::Checking;
        let missing = matches!(m.login, Login::Missing | Login::Unregistered)
            || (m.login == Login::None
                && (m.prefs.server.is_empty() || m.prefs.user_id.is_empty()));
        if !(self.editing || missing) {
            return;
        }
        ui.heading(tr("서버 연결"));
        let wide = ui.available_width().min(480.0);
        let mut enter = false;
        ui.vertical(|ui| {
            ui.spacing_mut().item_spacing.y = 6.0;
            for (label, text) in [
                (tr("서버 주소"), &mut self.server_text),
                (tr("사용자 ID"), &mut self.user_text),
            ] {
                let label = ui.label(label);
                let r = ui.add(theme::field(text, wide)).labelled_by(label.id);
                enter |= r.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                ui.add_space(4.0);
            }
        });
        if m.login == Login::Missing {
            ui.colored_label(theme::of(ui).trouble_ink, m.login.text());
        }
        ui.horizontal(|ui| {
            let ready = !m.syncing && !checking;
            if theme::main_button(ui, ready, tr("확인")).clicked() || (enter && ready) {
                act.push(Action::Login);
            }
            if self.editing && !missing && ui.button(tr("취소")).clicked() {
                self.editing = false;
                self.server_text = m.prefs.server.clone();
                self.user_text = m.prefs.user_id.clone();
            }
            if checking {
                ui.spinner();
            }
        });
        ui.add_space(12.0);
    }

    fn sources(&mut self, ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
        let empty = m.prefs.sources.is_empty();
        ui.horizontal(|ui| {
            ui.heading(tr("소스"));
            if !empty {
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.button(tr("Zotero 추가")).clicked() {
                        self.zotero = Some(ZoteroForm::default());
                    }
                    if ui.button(tr("폴더 추가")).clicked() {
                        act.push(Action::PickFolder);
                    }
                });
            }
        });
        let p = theme::of(ui);
        egui::Frame::NONE
            .fill(p.surface)
            .stroke(egui::Stroke::new(1.0, p.line))
            .corner_radius(8)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.spacing_mut().item_spacing.y = 0.0;
                if empty {
                    egui::Frame::NONE.inner_margin(20).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.spacing_mut().item_spacing.y = 12.0;
                        ui.label(tr("PDF가 든 폴더나 Zotero 라이브러리를 고르면, 서버에 없는 파일만 올립니다."));
                        ui.horizontal(|ui| {
                            let ready = m.server.is_some();
                            if theme::main_button(ui, ready, tr("폴더 추가")).clicked() {
                                act.push(Action::PickFolder);
                            }
                            if ui.button(tr("Zotero 추가")).clicked() {
                                self.zotero = Some(ZoteroForm::default());
                            }
                        });
                    });
                }
                for (i, s) in m.prefs.sources.iter().enumerate() {
                    source_row(ui, m, s, i > 0, act);
                }
            });
    }

    fn settings(&mut self, ui: &mut egui::Ui, m: &Model, act: &mut Vec<Action>) {
        ui.heading(tr("설정"));
        ui.spacing_mut().item_spacing.y = 0.0;
        if m.server.is_some() || !m.prefs.sources.is_empty() {
            watching(ui, m, act);
        }
        let known = !m.prefs.server.is_empty() && !m.prefs.user_id.is_empty();
        if known && !self.editing {
            let what = match &m.login {
                app::Login::Ok { user, version } => t(
                    "{user} 계정으로 연결됨. {server} (서버 {version})",
                    &[
                        ("user", user),
                        ("server", &m.prefs.server),
                        ("version", version),
                    ],
                ),
                _ => format!("{}, {}", m.prefs.user_id, m.prefs.server),
            };
            setting(ui, &tr("서버 연결"), &what, |ui| {
                let free = !m.syncing && m.login != app::Login::Checking;
                if ui
                    .add_enabled(free, egui::Button::new(tr("변경")))
                    .clicked()
                {
                    self.editing = true;
                }
            });
        }
        setting(ui, &tr("언어"), "", |ui| {
            let now = i18n::language();
            let label = i18n::LANGUAGES
                .iter()
                .find(|(c, _)| *c == now)
                .map_or("", |(_, l)| l);
            ui.add_enabled_ui(!m.busy() && !m.updating, |ui| {
                egui::ComboBox::from_id_salt("language")
                    .selected_text(label)
                    .show_ui(ui, |ui| {
                        for (code, name) in i18n::LANGUAGES {
                            if ui.selectable_label(code == now, name).clicked() && code != now {
                                act.push(Action::Language(code.to_owned()));
                            }
                        }
                    });
            });
        });
        // The installed copy asks the server for a new version by itself every 6 hours;
        // [업데이트 확인] asks now.
        let about = if m.update_note.is_empty() {
            format!("PaperMeister Sync {}, PaleoBytes", pmsync::VERSION)
        } else {
            m.update_note.clone()
        };
        setting(ui, &tr("버전"), &about, |ui| {
            if !m.updates {
                return;
            }
            let free = m.server.is_some() && !m.updating;
            let mut check = ui.add_enabled(free, egui::Button::new(tr("업데이트 확인")));
            if let Some(why) = m.sync_blocked().filter(|_| m.server.is_none()) {
                check = check.on_disabled_hover_text(why);
            }
            if check.clicked() {
                act.push(Action::CheckUpdate);
            }
            if m.updating {
                ui.spinner();
            }
        });
    }

    /// What happened: its last line, or all of it.
    fn log(&mut self, ui: &mut egui::Ui, m: &Model) {
        let p = theme::of(ui);
        let frame = egui::Frame::NONE
            .fill(p.surface)
            .inner_margin(egui::Margin::symmetric(24, 8));
        let bar = |ui: &mut egui::Ui, open: &mut bool| {
            ui.horizontal(|ui| {
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    let words = if *open {
                        tr("기록 접기")
                    } else {
                        tr("기록 보기")
                    };
                    if theme::quiet_button(ui, words).clicked() {
                        *open = !*open;
                    }
                    ui.with_layout(egui::Layout::left_to_right(egui::Align::Center), |ui| {
                        if *open {
                            ui.label(egui::RichText::new(tr("기록")).font(theme::strong(14.0)));
                        } else if let Some(last) = m.log.last() {
                            ui.add(
                                egui::Label::new(egui::RichText::new(last.trim()).color(p.muted))
                                    .truncate(),
                            );
                        }
                    });
                });
            });
        };
        if !self.log_open {
            egui::Panel::bottom("last line")
                .resizable(false)
                .frame(frame)
                .show(ui, |ui| bar(ui, &mut self.log_open));
            return;
        }
        egui::Panel::bottom("log")
            .resizable(true)
            .default_size(220.0)
            .min_size(120.0)
            .frame(frame)
            .show(ui, |ui| {
                bar(ui, &mut self.log_open);
                // The UI font, as 0.5's log: in Consolas's rows Malgun Gothic's Hangul stood
                // above the line, and the first row was cut at the top (kopridesktop, 12-22).
                let font = egui::TextStyle::Body.resolve(ui.style());
                let height = ui.text_style_height(&egui::TextStyle::Body);
                ui.spacing_mut().item_spacing.y = 4.0;
                egui::ScrollArea::both()
                    .stick_to_bottom(true)
                    .auto_shrink(false)
                    .show_rows(ui, height, m.log.len(), |ui, rows| {
                        for line in &m.log[rows] {
                            let (time, rest) = line.split_at(app::stamp_len(line));
                            let mut job = egui::text::LayoutJob::default();
                            for (text, color) in [(time, p.muted), (rest, p.ink)] {
                                job.append(
                                    text,
                                    0.0,
                                    egui::TextFormat::simple(font.clone(), color),
                                );
                            }
                            ui.add(egui::Label::new(job).selectable(true).extend());
                        }
                    });
            });
    }

    /// The dialogs of the window's own (adding a source, a warning).
    fn dialogs(&mut self, ctx: &egui::Context) -> Vec<Action> {
        let mut act = Vec::new();
        let (dialog, wide) = dialog_widths(ctx);
        if let Some(text) = &self.warning {
            let mut close = false;
            modal(ctx, "warning").show(ctx, |ui| {
                ui.set_width(400.0);
                ui.heading(tr("소스"));
                ui.label(text);
                ui.add_space(8.0);
                close = theme::main_button(ui, true, "OK".into()).clicked();
            });
            if close {
                self.warning = None;
            }
        }
        if let Some(form) = &mut self.folder {
            let (mut ok, mut cancel) = (false, false);
            modal(ctx, "folder").show(ctx, |ui| {
                ui.set_width(dialog);
                ui.heading(tr("폴더 추가"));
                egui::Grid::new("folder form")
                    .num_columns(2)
                    .min_col_width(LABEL_WIDTH)
                    .show(ui, |ui| {
                        ui.label(tr("동기화할 폴더"));
                        ui.add(theme::field(&mut form.path, wide));
                        ui.end_row();
                        ui.label(tr("서버에 보일 이름"));
                        ui.add(theme::field(&mut form.name, wide));
                        ui.end_row();
                    });
                ui.horizontal(|ui| {
                    let ready = !form.path.trim().is_empty() && !form.name.trim().is_empty();
                    ok = theme::main_button(ui, ready, "OK".into()).clicked();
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
            modal(ctx, "zotero").show(ctx, |ui| {
                ui.set_width(dialog);
                ui.heading(tr("Zotero 추가"));
                // Once its collections are here the account has done its part: one line, and
                // the room goes to the tree.
                let loaded = form.tree.as_ref().is_some_and(|t| !t.is_empty());
                if !loaded {
                ui.label(tr("User ID와 API 키는 zotero.org/settings/keys 에 있습니다."));
                }
                ui.add_space(4.0);
                let mut account_changed = false;
                egui::Grid::new("zotero form").num_columns(2).min_col_width(LABEL_WIDTH).show(ui, |ui| {
                    ui.label(tr("이름"));
                    ui.add(theme::field(&mut form.name, wide));
                    ui.end_row();
                    if loaded {
                        ui.label("User ID");
                        ui.horizontal(|ui| {
                            ui.label(form.library.trim());
                            account_changed = ui.button(tr("변경")).clicked();
                        });
                        ui.end_row();
                    } else {
                    ui.label("User ID");
                    account_changed |= ui
                        .add(
                            theme::field(&mut form.library, wide)
                                .id(egui::Id::unique(ZOTERO_ID)),
                        )
                        .changed();
                    ui.end_row();
                    ui.label(tr("API 키"));
                    account_changed |= ui
                        .add(
                            theme::field(&mut form.key, wide)
                                .id(egui::Id::unique(ZOTERO_KEY))
                                .password(true),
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
                            theme::field(&mut form.folder, if browse { wide - 100.0 } else { wide })
                                .hint_text(tr("선택: 비우면 서버에 없는 PDF만 Zotero 웹에서 받습니다")),
                        );
                        if browse
                            && ui.button(tr("찾아보기")).clicked()
                            && let Some(d) = pick_folder(&tr("Zotero 데이터 폴더"))
                        {
                            form.folder = d;
                        }
                    });
                    ui.end_row();
                    }
                    ui.label(tr("컬렉션"));
                    ui.horizontal_wrapped(|ui| {
                        let can = form.loading.is_none()
                            && !form.library.trim().is_empty()
                            && !form.key.trim().is_empty();
                        if !loaded {
load = ui.add_enabled(can, egui::Button::new(tr("컬렉션 불러오기"))).clicked();
}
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
                                // library has hundreds), never under 110.
                                .max_height((ui.ctx().content_rect().height() - 345.0).max(110.0))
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
                    ok = theme::main_button(ui, ready, "OK".into()).clicked();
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
            let mut m = app.model();
            if let Some(state) = &self.state {
                pose(&mut m, state);
                self.log_open |= state == "log" && self.frames == 0;
                self.listing |= state == "list" && self.frames == 0;
            }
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
            .with_inner_size(self_test_size().unwrap_or([780.0, 680.0]))
            .with_min_inner_size([520.0, 420.0])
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
            theme::install(&cc.egui_ctx);
            if self_test {
                match std::env::var("PMSYNC_SELF_TEST_THEME").as_deref() {
                    Ok("dark") => cc.egui_ctx.set_theme(egui::Theme::Dark),
                    Ok("light") => cc.egui_ctx.set_theme(egui::Theme::Light),
                    _ => {}
                }
                if let Some(z) = std::env::var("PMSYNC_SELF_TEST_ZOOM")
                    .ok()
                    .and_then(|z| z.parse().ok())
                {
                    cc.egui_ctx.set_zoom_factor(z);
                }
            }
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
            if !self_test {
                app.keep_log(&config::data_dir().join("logs"));
            }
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
                editing: false,
                checking: false,
                log_open: false,
                listing: false,
                state: std::env::var("PMSYNC_SELF_TEST_STATE")
                    .ok()
                    .filter(|_| self_test),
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
