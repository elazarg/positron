//! A sparse machine for small event handlers. Fork by copying the state.
//! Text is shared and immutable. A device can change only its own local state.
use crate::rv64::Core;

// Also the addresses used for independent execution in the second PMP cell.
pub const CODE: u64 = 0x81b0_0000;
pub const RAM: u64 = CODE + 0x1000;
pub const IO: u64 = CODE + 0x2000;

/// Implementors are trusted simulation code. Keep all mutable state local
/// to the snapshot. Reject addresses outside the modeled register set.
pub trait Device {
    fn read(&mut self, offset: u64, width: usize) -> Option<u64>;
    fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()>;
}

#[derive(Clone, Copy)]
pub struct Machine<'a, D, const N: usize> {
    text: &'a [u32],
    pub ram: [u8; N],
    pub device: D,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Stop {
    Trap { pc: u64, cause: u64, value: u64 },
    Budget { pc: u64 },
}

// Registers die at the callback boundary. Keep them off the forked state.
struct Cpu<'m, 'a, D, const N: usize> {
    regs: [u64; 33],
    machine: &'m mut Machine<'a, D, N>,
}

impl<'a, D: Device, const N: usize> Machine<'a, D, N> {
    pub fn new(text: &'a [u32], ram: [u8; N], device: D) -> Self {
        assert!(text.len() <= 1024 && N <= 4096);
        Self { text, ram, device }
    }

    /// One atomic callback in logical time. The interrupt source enters in
    /// a2. RAM and the peripheral survive. Only EBREAK returns normally.
    pub fn interrupt(&mut self, source: u64, budget: u32) -> Result<u32, Stop> {
        let mut cpu = Cpu {
            regs: [0; 33],
            machine: self,
        };
        cpu.regs[10..13].copy_from_slice(&[IO, RAM, source]);
        cpu.regs[32] = CODE;
        for count in 1..=budget {
            match cpu.step() {
                Ok(()) => (),
                Err((3, _)) => return Ok(count),
                Err((cause, value)) => {
                    return Err(Stop::Trap {
                        pc: cpu.regs[32],
                        cause,
                        value,
                    })
                }
            }
        }
        Err(Stop::Budget { pc: cpu.regs[32] })
    }
}

impl<D: Device, const N: usize> Core for Cpu<'_, '_, D, N> {
    fn registers(&mut self) -> &mut [u64] {
        &mut self.regs
    }
    fn fetch(&self, pc: u64) -> Option<u32> {
        self.machine
            .text
            .get(usize::try_from(pc.checked_sub(CODE)? / 4).ok()?)
            .copied()
    }
    fn load(&mut self, addr: u64, width: usize) -> Option<u64> {
        if let Some(offset) = addr.checked_sub(IO) {
            return self.machine.device.read(offset, width);
        }
        let at = addr.checked_sub(RAM)? as usize;
        let mut bytes = [0; 8];
        bytes[..width].copy_from_slice(self.machine.ram.get(at..at + width)?);
        Some(u64::from_le_bytes(bytes))
    }
    fn store(&mut self, addr: u64, width: usize, value: u64) -> Option<()> {
        if let Some(offset) = addr.checked_sub(IO) {
            return self.machine.device.write(offset, width, value);
        }
        let at = addr.checked_sub(RAM)? as usize;
        self.machine
            .ram
            .get_mut(at..at + width)?
            .copy_from_slice(&value.to_le_bytes()[..width]);
        Some(())
    }
}

/// Bounded, stable queue. Skip idle time. At equal ticks the earlier
/// insertion runs first, including events newly scheduled for "now".
#[derive(Clone, Copy)]
pub struct Clock<E, const N: usize> {
    now: u32,
    events: [Option<(u32, E)>; N],
}

impl<E: Copy, const N: usize> Clock<E, N> {
    pub const EMPTY: Self = Self {
        now: 0,
        events: [None; N],
    };

    pub fn now(&self) -> u32 {
        self.now
    }

    pub fn after(&mut self, ticks: u32, event: E) -> Option<()> {
        let when = self.now.checked_add(ticks)?;
        let mut i = self.events.iter().position(Option::is_none)?;
        while i > 0 && self.events[i - 1]?.0 > when {
            self.events[i] = self.events[i - 1];
            i -= 1;
        }
        self.events[i] = Some((when, event));
        Some(())
    }

    pub fn pop(&mut self) -> Option<E> {
        let (when, event) = self.events.first().copied()??;
        self.now = when;
        self.events.rotate_left(1);
        *self.events.last_mut()? = None;
        Some(event)
    }
}
