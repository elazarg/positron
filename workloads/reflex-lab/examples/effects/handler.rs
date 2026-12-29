//! Actual callback code. The remembered byte is the previous decision.
//! The adapter supplies a wire sample and a separate completion bit.
use reflex_lab::sim::{Device, Machine};

pub const WORDS: usize = 16;
pub type Code = [u32; WORDS];

pub fn emit(table: u16) -> Code {
    let bits = u32::from(table);
    [
        0x0005c283,                       // lbu t0,0(a1)
        0x00154303,                       // lbu t1,1(a0)
        0x006282b3,                       // add t0,t0,t1
        0x00161313,                       // slli t1,a2,1
        0x00c30333,                       // add t1,t1,a2
        0x006282b3,                       // add t0,t0,t1
        0x00129293,                       // slli t0,t0,1
        0x00054303,                       // lbu t1,0(a0)
        0x0062e2b3,                       // or t0,t0,t1
        ((bits + 0x800) & !4095) | 0x337, // lui t1,%hi(table)
        bits << 20 | 0x30313,             // addi t1,t1,%lo(table)
        0x005352b3,                       // srl t0,t1,t0
        0x0012f293,                       // andi t0,t0,1
        0x00558023,                       // sb t0,0(a1)
        0x02550423,                       // sb t0,40(a0)
        0x00100073,                       // ebreak
    ]
}

struct Adapter {
    input: [u8; 2],
    action: Option<u8>,
}

impl Device for Adapter {
    fn read(&mut self, offset: u64, width: usize) -> Option<u64> {
        if width != 1 {
            return None;
        }
        self.input.get(offset as usize).copied().map(u64::from)
    }

    fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()> {
        if offset != 40 || width != 1 || self.action.is_some() || value > 1 {
            return None;
        }
        self.action = Some(value as u8);
        Some(())
    }
}

// Reconstruct a transition table from the actual program before checking
// it in closed loop. The saved request must agree with the command.
pub fn rehearse(code: &Code) -> Option<u16> {
    let mut result = 0;
    for key in 0u8..12 {
        let mode = key % 6 / 2;
        let adapter = Adapter {
            input: [key & 1, u8::from(mode == 2)],
            action: None,
        };
        let mut m = Machine::new(code, [u8::from(mode != 0)], adapter);
        if m.interrupt(u64::from(key / 6), WORDS as u32) != Ok(WORDS as u32) {
            return None;
        }
        let action = m.device.action?;
        if m.ram[0] != action {
            return None;
        }
        result |= u16::from(action) << key;
    }
    Some(result)
}
