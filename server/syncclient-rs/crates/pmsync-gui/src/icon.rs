//! The program's icon, drawn at start as the Python window drew it: a blue rounded square
//! with a white "PM". The letters are a 5×7 bitmap, so no font is needed for them.

const BLUE: [u8; 3] = [0x25, 0x63, 0xa8];
const P: [&str; 7] = [
    "11110", "10001", "10001", "11110", "10000", "10000", "10000",
];
const M: [&str; 7] = [
    "10001", "11011", "10101", "10101", "10001", "10001", "10001",
];

/// RGBA, `size`×`size`.
pub fn rgba(size: u32) -> Vec<u8> {
    let s = size as f32;
    let (margin, radius) = (s * 2.0 / 64.0, s * 12.0 / 64.0);
    let cell = s / 16.0; // a glyph is 5×7 cells; the two with a cell between, centred
    let (left, top) = ((s - 11.0 * cell) / 2.0, (s - 7.0 * cell) / 2.0);
    let mut out = Vec::with_capacity((size * size * 4) as usize);
    for y in 0..size {
        for x in 0..size {
            let (px, py) = (x as f32 + 0.5, y as f32 + 0.5);
            // Inside the rounded square?
            let (lo, hi) = (margin + radius, s - margin - radius);
            let dx = if px < lo {
                lo - px
            } else if px > hi {
                px - hi
            } else {
                0.0
            };
            let dy = if py < lo {
                lo - py
            } else if py > hi {
                py - hi
            } else {
                0.0
            };
            let edge = radius - (dx * dx + dy * dy).sqrt();
            let inside = px >= margin && px <= s - margin && py >= margin && py <= s - margin;
            let alpha = if inside {
                (edge + 0.5).clamp(0.0, 1.0)
            } else {
                0.0
            };
            // On a letter?
            let (gx, gy) = (((px - left) / cell).floor(), ((py - top) / cell).floor());
            let lit = (0.0..7.0).contains(&gy) && {
                let (row, col) = (gy as usize, gx as i32);
                match col {
                    0..=4 => P[row].as_bytes()[col as usize] == b'1',
                    6..=10 => M[row].as_bytes()[(col - 6) as usize] == b'1',
                    _ => false,
                }
            };
            let [r, g, b] = if lit { [255, 255, 255] } else { BLUE };
            out.extend_from_slice(&[r, g, b, (alpha * 255.0) as u8]);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_blue_square_with_white_letters_and_clear_corners() {
        let px = super::rgba(64);
        let at = |x: usize, y: usize| &px[(y * 64 + x) * 4..(y * 64 + x) * 4 + 4];
        assert_eq!(at(0, 0)[3], 0); // a corner
        assert_eq!(at(32, 6), [0x25, 0x63, 0xa8, 255]); // the square
        assert_eq!(at(10 + 1, 18 + 1), [255, 255, 255, 255]); // the P's stem
    }
}
