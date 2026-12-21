//! `PaperMeisterSync` — the window. Still the R0 placeholder (R4 builds the real one): the
//! version and the fonts it found. All its fonts come from the operating system
//! (`pmsync::fonts`); egui's own are left out of the program.
//!
//! `--self-test` opens the window and closes it at once with 0 — the build's smoke test,
//! as in the Python 0.5 window: it proves the renderer starts on that machine.

// No console window behind the program on Windows (release builds).
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use std::process::ExitCode;
use std::sync::Arc;

use eframe::egui;
use pmsync::fonts::{FontFile, UiFonts};

struct App {
    self_test: bool,
    fonts: String,
}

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

impl eframe::App for App {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        egui::CentralPanel::default().show(ui, |ui| {
            ui.heading(format!("PaperMeister Sync {}", pmsync::VERSION));
            ui.label(format!("글꼴 (fonts): {}", self.fonts));
            ui.monospace("pmsync ✔ ⏷ → 한글");
        });
        if self.self_test {
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
        }
    }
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
    let self_test = std::env::args().skip(1).any(|a| a == "--self-test");
    let fonts = pmsync::fonts::ui_fonts();
    if fonts.text.is_empty() {
        return tell_and_stop(
            "No usable font was found on this computer (Malgun Gothic, Segoe UI, Arial or Tahoma).",
        );
    }
    let names = fonts.names().join(", ");
    let defs = definitions(&fonts);
    drop(fonts);
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title(format!("PaperMeister Sync {}", pmsync::VERSION))
            .with_inner_size([560.0, 420.0]),
        ..Default::default()
    };
    match eframe::run_native(
        "PaperMeister Sync",
        options,
        Box::new(move |cc| {
            cc.egui_ctx.set_fonts(defs);
            Ok(Box::new(App {
                self_test,
                fonts: names,
            }))
        }),
    ) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => tell_and_stop(&format!("the window could not open: {err}")),
    }
}
