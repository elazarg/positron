//! Shared CPU renderer. The x86 display image compiles this file as a COFF object.
use core::ptr::write_volatile;

const BG: u32 = 0x071521;
const INK: u32 = 0xeff7ff;
const DIM: u32 = 0x92b0c5;
const BLUE: u32 = 0x61ddeb;
const GREEN: u32 = 0x60e6ad;
const LINE: u32 = 0x1c3446;

struct Canvas {
    base: *mut u32,
    pitch: u32,
    rgb: bool,
    scale: u32,
}
impl Canvas {
    fn rect(&self, x: u32, y: u32, w: u32, h: u32, color: u32) {
        let c = if self.rgb {
            color.swap_bytes() >> 8
        } else {
            color
        };
        for row in y * self.scale..(y + h) * self.scale {
            let start = (row * self.pitch + x * self.scale) as usize;
            for i in 0..w * self.scale {
                // All coordinates are in the validated viewport.
                unsafe {
                    write_volatile(self.base.add(start + i as usize), c);
                }
            }
        }
    }
    fn text(&self, mut x: u32, y: u32, k: u32, color: u32, s: &[u8]) {
        for &ch in s {
            let mut bits = glyph(ch);
            for r in 0..7 {
                for i in 0..5 {
                    if bits & (16 >> i) != 0 {
                        self.rect(x + i * k, y + r * k, k, k, color);
                    }
                }
                bits >>= 5;
            }
            x += 6 * k;
        }
    }
    fn number(&self, mut right: u32, y: u32, k: u32, mut n: u64) {
        loop {
            right -= 6 * k;
            self.text(right, y, k, INK, &[b'0' + (n % 10) as u8]);
            n /= 10;
            if n == 0 {
                break;
            }
        }
    }
}

/// # Safety
/// The caller must own a writable, aligned framebuffer of at least pitch * h
/// pixels. Format 0 is RGBx and 1 is BGRx. Stage 7 denotes the hosted operator.
#[no_mangle]
pub unsafe extern "C" fn paint_panel(
    base: *mut u32,
    w: u32,
    h: u32,
    pitch: u32,
    format: u32,
    stage: u32,
    value: u64,
    philips: u32,
    count: u32,
) {
    if w < 640
        || h < 480
        || pitch < w
        || pitch.checked_mul(h).is_none()
        || format > 1
        || base.is_null()
    {
        return;
    }
    if w > 16384 || h > 16384 {
        return;
    }
    let mut s = Canvas {
        base,
        pitch,
        rgb: format == 0,
        scale: 1,
    };
    s.rect(0, 0, w, h, BG);
    let k = (w / 640).min(h / 440);
    s.base = base.add((((h - 400 * k) / 2) * pitch + (w - 600 * k) / 2) as usize);
    s.scale = k;
    let host = stage == 7;
    let accent = match stage {
        0 => 0xff836e,
        6 | 7 => GREEN,
        _ => BLUE,
    };
    s.rect(0, 0, 24, 24, BLUE);
    s.rect(10, 4, 4, 16, BG);
    s.rect(4, 10, 16, 4, BG);
    s.text(36, 2, 3, INK, b"POSITRON");
    s.text(
        432,
        6,
        2,
        BLUE,
        if host { b"RV64  WINDOWS" } else { b"X86  UEFI" },
    );
    s.rect(0, 44, 600, 1, LINE);
    s.text(
        0,
        74,
        2,
        DIM,
        if host { b"SUM 1 TO" } else { b"GATE SELF TEST" },
    );
    if host {
        s.number(252, 74, 2, count as u64);
        s.number(600, 110, if value < 100_000_000_000 { 9 } else { 4 }, value);
    } else {
        s.text(
            0,
            110,
            9,
            accent,
            match stage {
                0 => b"FAULT",
                6 => b"PASS",
                _ => b"RUNNING",
            },
        );
        s.number(600, 154, 2, value);
    }
    for n in 0..6 {
        s.rect(n * 101, 202, 95, 4, if n < stage { accent } else { LINE });
    }
    s.text(0, 237, 2, DIM, b"DISPLAY");
    s.text(310, 237, 2, DIM, b"RESOLUTION");
    s.text(
        0,
        265,
        3,
        INK,
        if philips != 0 {
            b"PHL 273V5"
        } else if host {
            b"DESKTOP"
        } else {
            b"FIRMWARE"
        },
    );
    s.number(404, 265, 3, w as u64);
    s.text(416, 265, 3, BLUE, b"X");
    s.number(532, 265, 3, h as u64);
    s.rect(0, 320, 600, 1, LINE);
    if host {
        s.text(0, 350, 2, accent, b"RAM AND REGISTERS VERIFIED");
        s.text(0, 384, 2, DIM, b"SPACE  NEXT SUM       ESC  CLOSE");
    } else {
        s.text(0, 350, 2, DIM, b"FRAMEBUFFERS");
        s.number(182, 350, 2, count as u64);
        s.text(
            0,
            384,
            2,
            DIM,
            if stage == 0 || stage == 6 {
                b"POWER OFF TO EXIT"
            } else {
                b"CHECKS IN PROGRESS"
            },
        );
    }
}

// Five bits per scanline, packed from the gate's draw.h alphabet.
fn glyph(ch: u8) -> u64 {
    match ch {
        b'0' => 0x3a39ace2e,
        b'1' => 0x388421184,
        b'2' => 0x7d041062e,
        b'3' => 0x78217043e,
        b'4' => 0x85f928c2,
        b'5' => 0x7821f421f,
        b'6' => 0x3a31f420e,
        b'7' => 0x21082083f,
        b'8' => 0x3a317462e,
        b'9' => 0x38217c62e,
        b'A' => 0x4631fc62e,
        b'B' => 0x7a31f463e,
        b'C' => 0x3e108420f,
        b'D' => 0x7a318c63e,
        b'E' => 0x7e10f421f,
        b'F' => 0x4210f421f,
        b'G' => 0x3e31bc20f,
        b'H' => 0x4631fc631,
        b'I' => 0x38842108e,
        b'J' => 0x324210847,
        b'K' => 0x4654c5251,
        b'L' => 0x7e1084210,
        b'M' => 0x4631ad771,
        b'N' => 0x4673ae731,
        b'O' => 0x3a318c62e,
        b'P' => 0x4210f463e,
        b'Q' => 0x36558c62e,
        b'R' => 0x4654f463e,
        b'S' => 0x78217420f,
        b'T' => 0x10842109f,
        b'U' => 0x3a318c631,
        b'V' => 0x11518c631,
        b'W' => 0x4775ac631,
        b'X' => 0x462a22a31,
        b'Y' => 0x108422a31,
        b'Z' => 0x7e082083f,
        _ => 0,
    }
}
