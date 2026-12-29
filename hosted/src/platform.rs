//! A process lends one execution context and a bounded guest address space.
use positron::{wire::*, *};
#[path = "../../workloads/reflex-lab/src/rv64.rs"]
mod rv64;
use rv64::Core;

const BASE: u64 = 0x8000_0000;
const ROM: usize = 4096;
pub struct Host {
    mem: Vec<u8>,
    regs: [u64; SNAPSHOT_WORDS],
    pub running: bool,
}
impl Host {
    pub fn new() -> Self {
        let mut mem = vec![0; 4 * 1024 * 1024];
        let info = b"POSITRON hosted v1; RV64I user subset; RAM 0x80001000..0x80400000; PEEK POKE RUN PARK REGS";
        mem[..info.len()].copy_from_slice(info);
        Self {
            mem,
            regs: [0; SNAPSHOT_WORDS],
            running: false,
        }
    }
    fn offset(&self, addr: u64, n: usize) -> Option<usize> {
        let at = usize::try_from(addr.checked_sub(BASE)?).ok()?;
        (at.checked_add(n)? <= self.mem.len()).then_some(at)
    }
    pub fn hello(&self) -> [u8; 48] {
        let mut data = [0; 48];
        put16(&mut data, 0, PROTO_VERSION as u16);
        put16(&mut data, 2, 1);
        put32(&mut data, 4, 1);
        put64(&mut data, 16, BASE);
        put64(&mut data, 24, ROM as u64);
        data
    }
    fn encode(&self, buf: &mut [u8]) {
        for (i, &value) in self.regs.iter().enumerate() {
            put64(buf, i * 8, value);
        }
    }
    // Return to the port even if the installed program loops forever.
    pub fn quantum(&mut self) -> Option<[u8; 32 + SNAPSHOT_LEN]> {
        if !self.running {
            return None;
        }
        for _ in 0..256 {
            if let Err((cause, value)) = self.step() {
                self.running = false;
                self.regs[35] = cause;
                self.regs[36] = self.regs[32];
                self.regs[37] = value;
                let mut event = [0; 32 + SNAPSHOT_LEN];
                put64(&mut event, 8, cause);
                put64(&mut event, 16, value);
                put64(&mut event, 24, self.regs[32]);
                self.encode(&mut event[32..]);
                return Some(event);
            }
        }
        None
    }
}
impl Core for Host {
    fn registers(&mut self) -> &mut [u64] {
        &mut self.regs
    }
    fn fetch(&self, pc: u64) -> Option<u32> {
        Some(get32(&self.mem, self.offset(pc, 4)?))
    }
    fn load(&mut self, addr: u64, width: usize) -> Option<u64> {
        let at = self.offset(addr, width)?;
        let mut bytes = [0; 8];
        bytes[..width].copy_from_slice(&self.mem[at..at + width]);
        Some(u64::from_le_bytes(bytes))
    }
    fn store(&mut self, addr: u64, width: usize, value: u64) -> Option<()> {
        let at = self.offset(addr, width).filter(|&i| i >= ROM)?;
        self.mem[at..at + width].copy_from_slice(&value.to_le_bytes()[..width]);
        Some(())
    }
}
impl Machine for Host {
    fn gate_range(&self) -> (u64, u64) {
        (BASE, BASE + ROM as u64)
    }
    fn read(&mut self, address: u64, dst: &mut [u8]) -> Result<(), Refusal> {
        let at = self
            .offset(address, dst.len())
            .ok_or((NAK_ACCESS_FAULT, address))?;
        dst.copy_from_slice(&self.mem[at..at + dst.len()]);
        Ok(())
    }
    fn write(&mut self, address: u64, data: &[u8], _: &mut [u8]) -> Result<(), Refusal> {
        let at = self
            .offset(address, data.len())
            .filter(|&i| i >= ROM)
            .ok_or((NAK_ACCESS_FAULT, address))?;
        self.mem[at..at + data.len()].copy_from_slice(data);
        Ok(())
    }
    fn run(&mut self, hart: usize, privilege: u64, sets: &[(u16, u64)]) -> Result<(), Refusal> {
        if hart != 0 {
            return Err((NAK_BAD_HART, hart as u64));
        }
        if privilege != 0 {
            return Err((NAK_SOVEREIGNTY, privilege));
        }
        if self.running {
            return Err((NAK_HART_RUNNING, 0));
        }
        if !sets.iter().any(|s| s.0 == 32) || sets.iter().any(|s| s.0 > 32) {
            return Err((NAK_BAD_HART, 0));
        }
        for &(r, v) in sets {
            if r != 0 {
                self.regs[r as usize] = v;
            }
        }
        self.running = true;
        Ok(())
    }
    fn snapshot(
        &mut self,
        hart: usize,
        park: bool,
        dst: &mut [u8; MAX_BODY],
    ) -> Result<bool, Refusal> {
        if hart != 0 {
            return Err((NAK_BAD_HART, hart as u64));
        }
        if self.running && !park {
            return Err((NAK_HART_RUNNING, 0));
        }
        self.running = false;
        self.encode(dst);
        Ok(false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn instructions_cannot_modify_the_boot_page() {
        let mut m = Host::new();
        let code = BASE + ROM as u64;
        m.write(code, &0x00b53023u32.to_le_bytes(), &mut [])
            .unwrap(); // sd a1,0(a0)
        let original = m.mem[..ROM].to_vec();
        m.run(0, 0, &[(32, code), (10, BASE), (11, 42)]).unwrap();
        let trap = m.quantum().unwrap();
        assert_eq!((get64(&trap, 8), get64(&trap, 16)), (7, BASE));
        assert_eq!(original, m.mem[..ROM]);
        assert!(!m.running);
    }
    #[test]
    fn failed_start_preserves_the_context() {
        let mut m = Host::new();
        let before = m.regs;
        for sets in [&[(1, 3), (33, 4)][..], &[(10, 12)][..]] {
            assert!(m.run(0, 0, sets).is_err());
        }
        assert_eq!(m.run(0, 3, &[(32, BASE)]), Err((NAK_SOVEREIGNTY, 3)));
        assert_eq!(m.regs, before);
        assert!(!m.running);
    }
    #[test]
    fn looping_code_yields_and_can_be_replaced_after_a_fault() {
        let mut m = Host::new();
        let code = BASE + ROM as u64;
        m.write(code, &0x6fu32.to_le_bytes(), &mut []).unwrap();
        m.run(0, 0, &[(32, code), (0, 99)]).unwrap();
        assert!(m.quantum().is_none());
        let mut tx = [0; MAX_BODY];
        assert_eq!(m.snapshot(0, false, &mut tx), Err((NAK_HART_RUNNING, 0)));
        m.snapshot(0, true, &mut tx).unwrap();
        assert_eq!(get64(&tx, 0), 0);
        assert_eq!(get64(&tx, 256), code);
        m.run(0, 0, &[(32, u64::MAX - 3)]).unwrap();
        assert_eq!(get64(&m.quantum().unwrap(), 8), 1);
        m.write(code, &0xffffffffu32.to_le_bytes(), &mut [])
            .unwrap();
        m.run(0, 0, &[(32, code)]).unwrap();
        assert_eq!(get64(&m.quantum().unwrap(), 8), 2);
        m.write(code, &0x73u32.to_le_bytes(), &mut []).unwrap();
        m.run(0, 0, &[(32, code)]).unwrap();
        assert_eq!(get64(&m.quantum().unwrap(), 8), 8);
    }
}
