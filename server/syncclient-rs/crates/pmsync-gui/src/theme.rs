//! How the window looks: one palette for light and one for dark, two weights and four sizes
//! of the OS's own type, and the few widgets egui does not have.
//!
//! The one loud thing is the field at the top, in the icon's blue, which says how things
//! stand and fills as files go up. Everything under it is plain rows with lines between.

use eframe::egui::{
    self, Color32, CornerRadius, FontFamily, FontId, Margin, Stroke, TextStyle, vec2,
};

pub const STRONG: &str = "strong";

pub struct Palette {
    pub ground: Color32,
    pub surface: Color32,
    pub ink: Color32,
    pub muted: Color32,
    pub line: Color32,
    /// The edge of a field, a box, a switch that is off.
    pub edge: Color32,
    /// The icon's blue: the field, the main button, a switch that is on.
    pub blue: Color32,
    /// The part of the field an upload has filled.
    pub filled: Color32,
    pub waiting: Color32,
    pub trouble: Color32,
    /// Words of trouble on the ground.
    pub trouble_ink: Color32,
    pub tint: Color32,
}

const fn hex(v: u32) -> Color32 {
    Color32::from_rgb((v >> 16) as u8, (v >> 8) as u8, v as u8)
}

const LIGHT: Palette = Palette {
    ground: hex(0xf4f6f9),
    surface: hex(0xffffff),
    ink: hex(0x18222d),
    muted: hex(0x586675),
    line: hex(0xdbe1e8),
    edge: hex(0x9aa7b5),
    blue: hex(0x2563a8),
    filled: hex(0x174a85),
    waiting: hex(0x8a5700),
    trouble: hex(0xa3392c),
    trouble_ink: hex(0xa3392c),
    tint: hex(0xe3edf8),
};

const DARK: Palette = Palette {
    ground: hex(0x1a2028),
    surface: hex(0x242c36),
    ink: hex(0xe7ecf1),
    muted: hex(0xa0adba),
    line: hex(0x333e4a),
    edge: hex(0x647282),
    blue: hex(0x2a69b0),
    filled: hex(0x1a4a82),
    waiting: hex(0x7d5106),
    trouble: hex(0x963629),
    trouble_ink: hex(0xf09a8d),
    tint: hex(0x22364d),
};

pub fn palette(dark: bool) -> &'static Palette {
    if dark { &DARK } else { &LIGHT }
}

pub fn of(ui: &egui::Ui) -> &'static Palette {
    palette(ui.visuals().dark_mode)
}

pub fn strong(size: f32) -> FontId {
    FontId::new(size, FontFamily::Name(STRONG.into()))
}

pub fn install(ctx: &egui::Context) {
    for theme in [egui::Theme::Light, egui::Theme::Dark] {
        ctx.style_mut_of(theme, |s| {
            let p = palette(theme == egui::Theme::Dark);
            let plain = |size| FontId::new(size, FontFamily::Proportional);
            s.text_styles = [
                (TextStyle::Heading, strong(18.0)),
                (TextStyle::Body, plain(14.0)),
                (TextStyle::Button, plain(14.0)),
                (TextStyle::Small, plain(12.5)),
                (
                    TextStyle::Monospace,
                    FontId::new(13.0, FontFamily::Monospace),
                ),
            ]
            .into();
            s.spacing.item_spacing = vec2(8.0, 8.0);
            s.spacing.button_padding = vec2(14.0, 6.0);
            s.spacing.interact_size.y = 32.0;
            s.spacing.icon_width = 16.0;
            s.spacing.icon_width_inner = 10.0;
            s.spacing.window_margin = Margin::same(24);
            let v = &mut s.visuals;
            v.panel_fill = p.ground;
            v.window_fill = p.ground;
            v.window_stroke = Stroke::new(1.0, p.line);
            v.window_corner_radius = CornerRadius::same(10);
            v.extreme_bg_color = p.surface;
            v.text_edit_bg_color = Some(p.surface);
            v.weak_text_color = Some(p.muted);
            v.warn_fg_color = p.trouble_ink;
            v.error_fg_color = p.trouble_ink;
            v.selection.bg_fill = if v.dark_mode {
                hex(0x35608f)
            } else {
                hex(0xbcd6f2)
            };
            v.selection.stroke = Stroke::new(1.5, if v.dark_mode { hex(0x8fbdf0) } else { p.blue });
            let w = &mut v.widgets;
            w.noninteractive.bg_stroke = Stroke::new(1.0, p.line);
            w.noninteractive.fg_stroke = Stroke::new(1.0, p.ink);
            for (state, fill, edge) in [
                (&mut w.inactive, p.surface, p.edge),
                (&mut w.hovered, p.tint, p.blue),
                (&mut w.active, p.tint, p.blue),
                (&mut w.open, p.tint, p.blue),
            ] {
                state.bg_fill = fill;
                state.weak_bg_fill = fill;
                state.bg_stroke = Stroke::new(1.0, edge);
                state.fg_stroke = Stroke::new(1.5, p.ink);
                state.corner_radius = CornerRadius::same(6);
                state.expansion = 0.0;
            }
        });
    }
}

/// The one action a place is for.
pub fn main_button(ui: &mut egui::Ui, enabled: bool, text: String) -> egui::Response {
    let p = of(ui);
    let label = egui::RichText::new(text)
        .font(strong(14.0))
        .color(Color32::WHITE);
    ui.add_enabled(
        enabled,
        egui::Button::new(label).fill(p.blue).stroke(Stroke::NONE),
    )
}

/// A button that is only words, until the mouse is on it.
pub fn quiet_button(ui: &mut egui::Ui, text: String) -> egui::Response {
    let color = of(ui).muted;
    ui.add(egui::Button::new(egui::RichText::new(text).color(color)).frame_when_inactive(false))
}

/// A line to type in, `width` wide in all.
pub fn field(text: &mut String, width: f32) -> egui::TextEdit<'_> {
    egui::TextEdit::singleline(text)
        .margin(Margin::symmetric(10, 7))
        .desired_width(width)
}

/// A switch; its label is what assistive tools and the row beside it say.
pub fn switch(ui: &mut egui::Ui, on: &mut bool, label: &str) -> egui::Response {
    let (rect, mut r) = ui.allocate_exact_size(vec2(42.0, 24.0), egui::Sense::click());
    if r.clicked() {
        *on = !*on;
        r.mark_changed();
    }
    let (now, enabled) = (*on, ui.is_enabled());
    r.widget_info(|| egui::WidgetInfo::selected(egui::Role::Switch, enabled, now, label));
    let p = of(ui);
    let at = ui.ctx().animate_bool_responsive(r.id, *on);
    let (fill, knob, edge) = if *on {
        (p.blue, Color32::WHITE, p.blue)
    } else {
        (p.surface, p.muted, p.edge)
    };
    let paint = ui.painter();
    paint.rect(
        rect,
        12.0,
        fill,
        Stroke::new(1.0, edge),
        egui::StrokeKind::Inside,
    );
    let x = egui::lerp(rect.left() + 12.0..=rect.right() - 12.0, at);
    paint.circle_filled(egui::pos2(x, rect.center().y), 7.0, knob);
    if r.has_focus() {
        let ring = Stroke::new(2.0, ui.visuals().selection.stroke.color);
        paint.rect_stroke(rect.expand(3.0), 15.0, ring, egui::StrokeKind::Inside);
    }
    r.on_hover_cursor(egui::CursorIcon::PointingHand)
}

/// One line of text, cut with "…" at `width`.
pub fn one_line(
    ui: &egui::Ui,
    text: &str,
    font: FontId,
    color: Color32,
    width: f32,
) -> std::sync::Arc<egui::Galley> {
    lines(ui, text, font, color, width, 1)
}

pub fn lines(
    ui: &egui::Ui,
    text: &str,
    font: FontId,
    color: Color32,
    width: f32,
    most: usize,
) -> std::sync::Arc<egui::Galley> {
    let mut job = egui::text::LayoutJob::simple(text.to_owned(), font, color, width.max(20.0));
    job.wrap.max_rows = most;
    ui.painter().layout_job(job)
}

/// A path cut in the middle: its drive and its last folder say more than what is between.
pub fn middle(
    ui: &egui::Ui,
    text: &str,
    font: FontId,
    color: Color32,
    width: f32,
) -> std::sync::Arc<egui::Galley> {
    let fits = |s: &str| {
        let g = ui
            .painter()
            .layout_no_wrap(s.to_owned(), font.clone(), color);
        (g.size().x <= width).then_some(g)
    };
    if let Some(g) = fits(text) {
        return g;
    }
    let chars: Vec<char> = text.chars().collect();
    let (mut lo, mut hi, mut best) = (0, chars.len(), None);
    while lo < hi {
        let keep = (lo + hi).div_ceil(2);
        let head = keep / 3;
        let cut: String = chars[..head]
            .iter()
            .chain(&['…'])
            .chain(&chars[chars.len() - (keep - head)..])
            .collect();
        match fits(&cut) {
            Some(g) => {
                best = Some(g);
                lo = keep;
            }
            None => hi = keep - 1,
        }
    }
    best.unwrap_or_else(|| one_line(ui, text, font, color, width))
}

pub enum Sign {
    Folder,
    Library,
    Check,
    Clock,
    Alert,
    Plug,
}

/// The few signs the window needs, drawn (no glyph to be missing in an OS font). `rect` is
/// square.
pub fn sign(paint: &egui::Painter, rect: egui::Rect, sign: Sign, color: Color32) {
    let at = |x: f32, y: f32| rect.lerp_inside(vec2(x, y));
    let s = Stroke::new((rect.width() / 13.0).max(1.5), color);
    let line = |points: &[(f32, f32)]| {
        paint.line(points.iter().map(|(x, y)| at(*x, *y)).collect(), s);
    };
    let ring = || {
        paint.circle_stroke(rect.center(), rect.width() * 0.44, s);
    };
    match sign {
        Sign::Folder => line(&[
            (0.08, 0.82),
            (0.08, 0.2),
            (0.4, 0.2),
            (0.5, 0.34),
            (0.92, 0.34),
            (0.92, 0.82),
            (0.08, 0.82),
            (0.08, 0.5),
        ]),
        // Books on a shelf, one leaning.
        Sign::Library => {
            line(&[(0.06, 0.88), (0.94, 0.88)]);
            line(&[(0.16, 0.86), (0.16, 0.16)]);
            line(&[(0.34, 0.86), (0.34, 0.16)]);
            line(&[(0.52, 0.86), (0.52, 0.28)]);
            line(&[(0.86, 0.84), (0.68, 0.2)]);
        }
        Sign::Check => {
            ring();
            line(&[(0.3, 0.52), (0.44, 0.66), (0.71, 0.36)]);
        }
        Sign::Clock => {
            ring();
            line(&[(0.5, 0.26), (0.5, 0.53), (0.67, 0.62)]);
        }
        Sign::Alert => {
            ring();
            line(&[(0.5, 0.26), (0.5, 0.56)]);
            paint.circle_filled(at(0.5, 0.71), s.width * 0.75, color);
        }
        Sign::Plug => {
            line(&[(0.5, 0.95), (0.5, 0.72)]);
            line(&[(0.36, 0.08), (0.36, 0.32)]);
            line(&[(0.64, 0.08), (0.64, 0.32)]);
            line(&[
                (0.2, 0.34),
                (0.8, 0.34),
                (0.8, 0.5),
                (0.66, 0.7),
                (0.34, 0.7),
                (0.2, 0.5),
                (0.2, 0.34),
                (0.5, 0.34),
            ]);
        }
    }
}
