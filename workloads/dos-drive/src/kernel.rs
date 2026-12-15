//! Emit two leaf functions in this hart's private executable cell. The mailbox
//! carries typed fields only. Neither branch targets nor opcodes are supplied.
use core::arch::asm;
use core::mem::transmute;
use core::ptr::copy_nonoverlapping;

const RET: u32 = 0x8067;
const SECTOR: u32 = 512;

pub struct Kernel {
    words: [u32; 256],
    len: usize,
    split: usize,
}

impl Kernel {
    pub const fn empty() -> Self {
        Self {
            words: [0; 256],
            len: 0,
            split: 0,
        }
    }

    fn emit(&mut self, word: u32) {
        self.words[self.len] = word;
        self.len += 1;
    }

    fn field(&mut self, reg: u32, offset: u32) -> Option<()> {
        if offset >= SECTOR || offset & 1 != 0 {
            return None;
        }
        self.emit((offset << 20) | 0x55003 | (reg << 7)); // lhu reg,offset(a0)
        Some(())
    }

    pub fn compile(bytes: &[u8]) -> Option<Self> {
        let mask = u32::from_le_bytes(bytes.get(..4)?.try_into().ok()?);
        let rules = &bytes[4..];
        // Bits 0..23 keep the low nine result bits identical on RV32/RV64.
        if mask & 1 == 0 || mask >> 24 != 0 || rules.len() % 8 != 0 || rules.len() > 32 * 8 {
            return None;
        }
        let mut code = Self::empty();
        // At most 49 words. a0 starts with the unshifted term.
        code.emit(0x50293); // mv t0,a0
        for i in 1..24 {
            if mask & (1 << i) != 0 {
                code.emit((i << 20) | 0x2d313); // srli t1,t0,i
                code.emit(0x654533); // xor a0,a0,t1
            }
        }
        code.emit(0x1ff57513); // andi a0,a0,511
        code.emit(RET);
        code.split = code.len;
        // At most 32 * 6 + 2 words. a0 points at an aligned 512-byte
        // record and a1 holds an unsigned 16-bit parameter.
        for rule in rules.chunks_exact(8) {
            let word = |i: usize| u16::from_le_bytes([rule[i], rule[i + 1]]) as u32;
            code.field(5, word(0))?;
            let rhs = word(4);
            match rule[3] {
                0 => code.field(6, rhs)?,
                1 if rhs == 0 => code.emit(0x58313), // mv t1,a1
                2 => {
                    code.emit(((rhs + 2048) & !4095) | 0x337); // lui t1,hi
                    code.emit(((rhs & 4095) << 20) | 0x30313); // addi t1,t1,lo
                }
                _ => return None,
            }
            let inverse = *[1, 0, 7, 6, 7, 6].get(rule[2] as usize)?; // == != < >= > <=
            let (a, b) = if rule[2] >= 4 { (6, 5) } else { (5, 6) };
            // When false, jump forward exactly over li and ret.
            code.emit((b << 20) | (a << 15) | (inverse << 12) | 0x663);
            let action = word(6);
            if action >= 16 {
                return None;
            }
            code.emit((action << 20) | 0x513);
            code.emit(RET);
        }
        code.emit(0x513); // local
        code.emit(RET);
        Some(code)
    }

    pub unsafe fn publish(&self, buf: *mut u8) {
        let header = [self.split as u16, self.len as u16];
        copy_nonoverlapping(header.as_ptr().cast(), buf, 4);
        copy_nonoverlapping(self.words.as_ptr().cast(), buf.add(4), self.len * 4);
        asm!("fence.i", options(nostack));
    }

    pub fn installed(&self) -> bool {
        self.len != 0
    }

    pub unsafe fn slot(&self, block: u64) -> usize {
        let index: extern "C" fn(u64) -> usize = transmute(self.words.as_ptr());
        index(block)
    }

    pub unsafe fn classify(&self, data: *const u8, arg: u16) -> u64 {
        let decision: extern "C" fn(*const u8, u64) -> u64 =
            transmute(self.words.as_ptr().add(self.split));
        decision(data, arg as u64)
    }
}
