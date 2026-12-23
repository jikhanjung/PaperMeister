//! The window's fonts, read from the operating system at start.
//!
//! egui's own fonts (about 1 MB in the program) have no Hangul, so the window would need
//! an OS font for Korean anyway; it takes all its fonts from there instead. On Windows:
//! Segoe UI, with Malgun Gothic (on every Windows since Vista) for Hangul, Consolas for
//! fixed width, Segoe UI Symbol for the marks egui draws (✔, ⏷, …). With no text font at all the
//! window cannot show anything; the program says so in a message box (Windows) and stops.

use std::path::PathBuf;

/// One font file: a name for egui, its bytes, and the face index (`.ttc` holds several).
#[derive(Clone, Debug)]
pub struct FontFile {
    pub name: String,
    pub bytes: Vec<u8>,
    pub index: u32,
}

#[derive(Clone, Debug, Default)]
pub struct UiFonts {
    /// For all text, best first: the first that has a glyph draws it.
    pub text: Vec<FontFile>,
    /// As `text`, heavier: headings and names. Empty where there is none.
    pub strong: Vec<FontFile>,
    /// Fixed width, before `text`.
    pub mono: Option<FontFile>,
    /// After `text`, for symbols the text fonts lack.
    pub symbols: Option<FontFile>,
}

impl UiFonts {
    /// The names of the fonts in use, for the window's about line.
    pub fn names(&self) -> Vec<&str> {
        self.text
            .iter()
            .chain(&self.mono)
            .chain(&self.symbols)
            .map(|f| f.name.as_str())
            .collect()
    }
}

/// (text fonts, Korean-only fallbacks, mono, symbols): candidate paths, best first.
type Candidates = (Vec<PathBuf>, Vec<PathBuf>, Vec<PathBuf>, Vec<PathBuf>);

fn candidates() -> Candidates {
    let paths =
        |dir: PathBuf, names: &[&str]| names.iter().map(|n| dir.join(n)).collect::<Vec<_>>();
    if cfg!(windows) {
        let dir = std::env::var_os("WINDIR")
            .map_or_else(|| PathBuf::from(r"C:\Windows"), PathBuf::from)
            .join("Fonts");
        (
            paths(dir.clone(), &["segoeui.ttf", "arial.ttf", "tahoma.ttf"]),
            // Hangul after Latin, as Windows itself does: Malgun Gothic draws `\` as `₩`,
            // which turns every path into `D:₩a₩...`.
            paths(dir.clone(), &["malgun.ttf", "gulim.ttc", "batang.ttc"]),
            paths(dir.clone(), &["consola.ttf", "cour.ttf"]),
            paths(dir, &["seguisym.ttf"]),
        )
    } else if cfg!(target_os = "macos") {
        let dir = PathBuf::from("/System/Library/Fonts");
        (
            paths(dir.clone(), &["AppleSDGothicNeo.ttc", "Helvetica.ttc"]),
            vec![],
            paths(dir.clone(), &["Menlo.ttc"]),
            paths(dir, &["Apple Symbols.ttf"]),
        )
    } else {
        let p = |v: &[&str]| v.iter().map(PathBuf::from).collect::<Vec<_>>();
        (
            p(&[
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ]),
            // Hangul where no CJK font is installed (a build machine, not a user's).
            p(&["/usr/share/fonts/opentype/unifont/unifont.otf"]),
            p(&["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]),
            vec![],
        )
    }
}

fn read(path: &PathBuf) -> Option<FontFile> {
    let bytes = std::fs::read(path).ok()?;
    Some(FontFile {
        name: path.file_stem()?.to_string_lossy().into_owned(),
        bytes,
        index: 0,
    })
}

fn first(paths: &[PathBuf]) -> Option<FontFile> {
    paths.iter().find_map(read)
}

/// The heavier faces: Latin, then Hangul.
fn strong() -> [Vec<PathBuf>; 2] {
    if cfg!(windows) {
        let dir = std::env::var_os("WINDIR")
            .map_or_else(|| PathBuf::from(r"C:\Windows"), PathBuf::from)
            .join("Fonts");
        [
            vec![dir.join("seguisb.ttf"), dir.join("segoeuib.ttf")],
            vec![dir.join("malgunbd.ttf")],
        ]
    } else {
        let dejavu = PathBuf::from("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf");
        [vec![dejavu], vec![]]
    }
}

/// The fonts this computer has. `text` is empty when it has none of the candidates.
pub fn ui_fonts() -> UiFonts {
    let (text, korean, mono, symbols) = candidates();
    let mut out = UiFonts {
        mono: first(&mono),
        symbols: first(&symbols),
        ..UiFonts::default()
    };
    // The text font, then a Korean one for the glyphs it lacks (egui takes each glyph from
    // the first font that has it).
    out.text.extend(first(&text));
    out.text.extend(first(&korean));
    out.strong
        .extend(strong().iter().filter_map(|paths| first(paths)));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_platform_has_text_candidates() {
        assert!(!candidates().0.is_empty());
    }

    #[test]
    fn found_fonts_are_named_by_their_file() {
        let fonts = ui_fonts();
        for f in fonts.text.iter().chain(&fonts.mono) {
            assert!(!f.name.is_empty() && !f.bytes.is_empty());
        }
    }
}
