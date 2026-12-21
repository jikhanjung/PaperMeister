//! Fonts for Korean text in the window.
//!
//! egui's own fonts have no Hangul, and putting a CJK font in the program would undo the
//! size this rewrite is for. So the window reads one from the operating system at start;
//! with none, it shows the English strings.

use std::path::PathBuf;

/// Font files to try, best first. Each is a path and the face index within it
/// (`.ttc` collections hold several faces).
pub fn korean_font_candidates() -> Vec<(PathBuf, u32)> {
    let mut out = Vec::new();
    if cfg!(windows) {
        let windir =
            std::env::var_os("WINDIR").map_or_else(|| PathBuf::from(r"C:\Windows"), PathBuf::from);
        let fonts = windir.join("Fonts");
        out.push((fonts.join("malgun.ttf"), 0)); // Malgun Gothic, on every Windows since Vista
        out.push((fonts.join("gulim.ttc"), 0));
    } else if cfg!(target_os = "macos") {
        out.push((
            PathBuf::from("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
            0,
        ));
    } else {
        for p in [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        ] {
            out.push((PathBuf::from(p), 0));
        }
    }
    out
}

/// The first candidate that can be read: its name, bytes and face index.
pub fn load_korean_font() -> Option<(String, Vec<u8>, u32)> {
    korean_font_candidates()
        .into_iter()
        .find_map(|(path, index)| {
            let bytes = std::fs::read(&path).ok()?;
            let name = path.file_stem()?.to_string_lossy().into_owned();
            Some((name, bytes, index))
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn there_are_candidates_on_every_platform() {
        assert!(!korean_font_candidates().is_empty());
    }
}
