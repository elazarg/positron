//! Allocation-free RV64I subset shared by the hosted gate and reflex lab.
//! Only the implementing machine supplies memory, device effects and a PC.
//! Keep this module independent of either embedding and its address map.

fn sext(x: u32, bits: u32) -> u64 {
    ((x << (32 - bits)) as i32 >> (32 - bits)) as u64
}
fn word(x: u64) -> u64 {
    x as i32 as u64
}

pub trait Core {
    /// x0..x31, then PC. The caller initializes x0 to zero.
    fn registers(&mut self) -> &mut [u64];
    fn fetch(&self, pc: u64) -> Option<u32>;
    /// A naturally aligned little-endian access. Return None on a bus fault.
    fn load(&mut self, addr: u64, width: usize) -> Option<u64>;
    fn store(&mut self, addr: u64, width: usize, value: u64) -> Option<()>;

    fn step(&mut self) -> Result<(), (u64, u64)> {
        let pc = self.registers()[32];
        if pc & 3 != 0 {
            return Err((0, pc));
        }
        let ins = self.fetch(pc).ok_or((1, pc))?;
        let bad = (2, ins as u64);
        let a = self.registers()[(ins >> 15 & 31) as usize];
        let b = self.registers()[(ins >> 20 & 31) as usize];
        let f = (ins >> 12) & 7;
        let op = ins & 127;
        let mut next = pc.wrapping_add(4);
        let mut rd = (ins >> 7 & 31) as usize;
        let imm = sext(ins >> 20, 12);
        let value = match op {
            0x37 => sext(ins & !4095, 32),
            0x17 => pc.wrapping_add(sext(ins & !4095, 32)),
            0x6f => {
                let j = (ins >> 31) << 20
                    | (ins & 0xff000)
                    | ((ins >> 20) & 1) << 11
                    | (ins >> 21 & 1023) << 1;
                next = pc.wrapping_add(sext(j, 21));
                pc.wrapping_add(4)
            }
            0x67 if f == 0 => {
                next = a.wrapping_add(imm) & !1;
                pc.wrapping_add(4)
            }
            0x63 => {
                let take = match f {
                    0 => a == b,
                    1 => a != b,
                    4 => (a as i64) < b as i64,
                    5 => (a as i64) >= b as i64,
                    6 => a < b,
                    7 => a >= b,
                    _ => return Err(bad),
                };
                if take {
                    let d = (ins >> 31) << 12
                        | (ins >> 7 & 1) << 11
                        | (ins >> 25 & 63) << 5
                        | (ins >> 8 & 15) << 1;
                    next = pc.wrapping_add(sext(d, 13));
                }
                rd = 0;
                0
            }
            0x03 if f <= 6 => {
                let addr = a.wrapping_add(imm);
                let n = 1usize << (f & 3);
                if !addr.is_multiple_of(n as u64) {
                    return Err((4, addr));
                }
                let x = self.load(addr, n).ok_or((5, addr))?;
                if f < 3 {
                    sext(x as u32, 8 * n as u32)
                } else {
                    x
                }
            }
            0x23 if f <= 3 => {
                let addr = a.wrapping_add(sext((ins >> 25) << 5 | rd as u32, 12));
                let n = 1usize << f;
                if !addr.is_multiple_of(n as u64) {
                    return Err((6, addr));
                }
                self.store(addr, n, b).ok_or((7, addr))?;
                rd = 0;
                0
            }
            0x13 | 0x33 | 0x1b | 0x3b => {
                let narrow = op & 8 != 0;
                let immediate = op & 32 == 0;
                let rhs = if immediate { imm } else { b };
                let sh = rhs & if narrow { 31 } else { 63 };
                let mode = if !immediate {
                    ins >> 25
                } else if f == 1 || f == 5 {
                    (ins >> 25) & if narrow { 127 } else { 126 }
                } else {
                    0
                };
                let x = match (mode, f) {
                    (0, 0) => a.wrapping_add(rhs),
                    (32, 0) if !immediate => a.wrapping_sub(rhs),
                    (0, 1) => a << sh,
                    (0, 2) if !narrow => ((a as i64) < rhs as i64) as u64,
                    (0, 3) if !narrow => (a < rhs) as u64,
                    (0, 4) if !narrow => a ^ rhs,
                    (0, 5) if narrow => (a as u32 >> sh) as u64,
                    (0, 5) => a >> sh,
                    (32, 5) if narrow => (a as i32 >> sh) as u64,
                    (32, 5) => (a as i64 >> sh) as u64,
                    (0, 6) if !narrow => a | rhs,
                    (0, 7) if !narrow => a & rhs,
                    _ => return Err(bad),
                };
                if narrow {
                    word(x)
                } else {
                    x
                }
            }
            0x0f if f == 0 => {
                rd = 0;
                0
            }
            0x73 if ins == 0x73 => return Err((8, 0)),
            0x73 if ins == 0x100073 => return Err((3, pc)),
            _ => return Err(bad),
        };
        if next & 3 != 0 {
            return Err((0, next));
        }
        if rd != 0 {
            self.registers()[rd] = value;
        }
        self.registers()[32] = next;
        Ok(())
    }
}
