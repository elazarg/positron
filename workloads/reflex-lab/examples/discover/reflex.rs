//! The program consumes a raw notification bit, maintains two bits of
//! history and decides whether to service the adapter. Its only parameter
//! is a sixteen-bit constant. A callback never sees the arrival stream.
use reflex_lab::sim::{Device, Machine};

pub const WORDS: usize = 14;
pub type Code = [u32; WORDS];

pub fn emit(table: u16) -> Code {
    let bits = table as u32;
    [
        0x0005c283,                       // lbu t0,0(a1)
        0x00129293,                       // slli t0,t0,1
        0x00054303,                       // lbu t1,0(a0)
        0x0062e2b3,                       // or t0,t0,t1
        0x0032f313,                       // andi t1,t0,3
        0x00658023,                       // sb t1,0(a1)
        0x00361313,                       // slli t1,a2,3
        0x0062e2b3,                       // or t0,t0,t1
        ((bits + 0x800) & !4095) | 0x337, // lui t1,%hi(table)
        bits << 20 | 0x30313,             // addi t1,t1,%lo(table)
        0x005352b3,                       // srl t0,t1,t0
        0x0012f293,                       // andi t0,t0,1
        0x02550423,                       // sb t0,40(a0)
        0x00100073,                       // ebreak
    ]
}

struct Wire {
    bit: u8,
    service: Option<u8>,
}

impl Device for Wire {
    fn read(&mut self, offset: u64, width: usize) -> Option<u64> {
        (offset == 0 && width == 1).then_some(self.bit.into())
    }

    fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()> {
        if offset != 40 || width != 1 || self.service.is_some() || value as u8 > 1 {
            return None;
        }
        self.service = Some(value as u8);
        Some(())
    }
}

// Rehearse every state transition, including those unreachable on the
// current attachment. Trap, spin, wrong history or missing write all fail.
pub fn check(code: &Code, table: u16) -> bool {
    (0u8..16).all(|key| {
        let wire = Wire {
            bit: key & 1,
            service: None,
        };
        let mut machine = Machine::new(code, [key >> 1 & 3], wire);
        machine.interrupt((key >> 3).into(), WORDS as u32) == Ok(WORDS as u32)
            && machine.device.service == Some((table >> key & 1) as u8)
            && machine.ram == [key & 3]
    })
}
