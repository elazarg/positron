//! Two calls. First request a span in blocks, then decide whether the
//! returned count and charge justify forwarding bytes for comparison.
use super::plan::{rounded, BLOCK, MAX};
use reflex_lab::sim::{Device, Machine};

const WORDS: usize = 15;
type Code = [u32; WORDS];

pub fn emit(unit: u16) -> Code {
    let shift = unit.ilog2() << 20;
    [
        0x00055303,         // lhu  t1,0(a0)   length
        0xfff30293,         // addi t0,t1,-1
        0x0092d293 + shift, // srli t0,t0,9+log2(unit)
        0x00128293,         // addi t0,t0,1
        0x00029293 | shift, // slli t0,t0,log2(unit)
        0x02060063,         // beq  a2,zero,output
        0x00255383,         // lhu  t2,2(a0)   returned
        0x00734333,         // xor  t1,t1,t2
        0x00929293,         // slli t0,t0,9
        0x00456383,         // lwu  t2,4(a0)   charge
        0x0072c2b3,         // xor  t0,t0,t2
        0x0062e2b3,         // or   t0,t0,t1
        0x0012b293,         // sltiu t0,t0,1
        0x02550423,         // output: sb t0,40(a0)
        0x00100073,         // ebreak
    ]
}

struct Port {
    size: u16,
    count: u16,
    charge: u32,
    output: Option<u8>,
}

impl Device for Port {
    fn read(&mut self, offset: u64, width: usize) -> Option<u64> {
        match (offset, width) {
            (0, 2) => Some(self.size.into()),
            (2, 2) => Some(self.count.into()),
            (4, 4) => Some(self.charge.into()),
            _ => None,
        }
    }

    fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()> {
        if (offset, width) != (40, 1) || self.output.is_some() {
            return None;
        }
        self.output = Some(value as u8);
        Some(())
    }
}

fn run(code: &Code, size: u16, result: Option<(u16, u32)>) -> Option<u8> {
    let (count, charge) = result.unwrap_or_default();
    let port = Port {
        size,
        count,
        charge,
        output: None,
    };
    let mut machine = Machine::new(code, [], port);
    let n = machine
        .interrupt(u64::from(result.is_some()), WORDS as u32)
        .ok()?;
    if n != if result.is_some() { WORDS as u32 } else { 8 } {
        return None;
    }
    machine.device.output
}

pub fn rehearse(code: &Code, unit: u16) -> bool {
    for size in 1..=MAX {
        let blocks = rounded(size, unit);
        if run(code, size, None) != Some(blocks as u8) {
            return false;
        }
        let charge = u32::from(blocks * BLOCK);
        for (count, actual, expected) in [
            (size, charge, 1),
            (size - 1, charge, 0),
            (size, 0, 0),
            (size, charge + 512, 0),
        ] {
            if run(code, size, Some((count, actual))) != Some(expected) {
                return false;
            }
        }
    }
    true
}
