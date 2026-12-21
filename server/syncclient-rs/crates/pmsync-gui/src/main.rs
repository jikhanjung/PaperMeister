//! `PaperMeisterSync` — the window. R0: an empty window with the version, and the Korean
//! font read from the operating system (devlog P01, "한글 글꼴").
//!
//! `--self-test` opens the window and closes it at once with 0 — the build's smoke test,
//! as in the Python 0.5 window: it proves the renderer starts on that machine.

// No console window behind the program on Windows (release builds).
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use std::process::ExitCode;

use eframe::egui;

struct App {
    self_test: bool,
    korean: Option<String>,
}

impl App {
    fn new(cc: &eframe::CreationContext<'_>, self_test: bool) -> Self {
        let korean = pmsync::fonts::load_korean_font().map(|(name, bytes, index)| {
            let mut data = egui::FontData::from_owned(bytes);
            data.index = index;
            let families = [egui::FontFamily::Proportional, egui::FontFamily::Monospace]
                .into_iter()
                .map(|family| egui::InsertFontFamily {
                    family,
                    priority: egui::FontPriority::Lowest,
                })
                .collect();
            cc.egui_ctx
                .add_font(egui::FontInsert::new(&name, data, families));
            name
        });
        Self { self_test, korean }
    }
}

impl eframe::App for App {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        egui::CentralPanel::default().show(ui, |ui| {
            ui.heading(format!("PaperMeister Sync {}", pmsync::VERSION));
            match &self.korean {
                Some(name) => ui.label(format!("한글 글꼴: {name}")),
                None => ui.label("No Korean font found; the window will be in English."),
            };
        });
        if self.self_test {
            ui.ctx().send_viewport_cmd(egui::ViewportCommand::Close);
        }
    }
}

fn main() -> ExitCode {
    let self_test = std::env::args().skip(1).any(|a| a == "--self-test");
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title(format!("PaperMeister Sync {}", pmsync::VERSION))
            .with_inner_size([560.0, 420.0]),
        ..Default::default()
    };
    match eframe::run_native(
        "PaperMeister Sync",
        options,
        Box::new(move |cc| Ok(Box::new(App::new(cc, self_test)))),
    ) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("PaperMeisterSync: {err}");
            ExitCode::FAILURE
        }
    }
}
