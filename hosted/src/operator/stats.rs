//! One implementation of the text statistics service. No editor or storage access.
use super::{memory, Operator, Result, CODE, OUTPUT};
use positron::{wire::MAX_PAYLOAD, PEEK, POKE};
use std::io::{self, Read, Write};
use std::net::TcpListener;
use std::process::Command;

const LIMIT: usize = 64 * 1024;
// RV64I. a1 is the UTF-8 byte count. a2 points at the result followed by the input.
// Valid UTF-8 has exactly one non-continuation byte per Unicode scalar.
const COUNT: [u32; 21] = [
    0x00000513, // li a0,0
    0x00860693, // addi a3,a2,8
    0x00000713, // li a4,0
    0x00a00793, // li a5,10
    0x02058a63, // beqz a1,done
    0x0006c283, // next: lbu t0,0(a3)
    0x00168693, // addi a3,a3,1
    0x0062d313, // srli t1,t0,6
    0x00234313, // xori t1,t1,2
    0x00603333, // snez t1,t1
    0x00650533, // add a0,a0,t1
    0x00f29463, // bne t0,a5,skip
    0x00170713, // addi a4,a4,1
    0xfff58593, // skip: addi a1,a1,-1
    0xfc059ee3, // bnez a1,next
    0x00f28463, // beq t0,a5,done
    0x00170713, // addi a4,a4,1 (last unterminated line)
    0x02071713, // done: slli a4,a4,32
    0x00e56533, // or a0,a0,a4
    0x00a63023, // sd a0,0(a2)
    0x00100073, // ebreak
];

impl Operator {
    fn count_text(&mut self, data: &[u8]) -> Result<(u32, u32)> {
        let text = std::str::from_utf8(data)?;
        for (i, chunk) in data.chunks(MAX_PAYLOAD).enumerate() {
            let addr = OUTPUT + 8 + (i * MAX_PAYLOAD) as u64;
            let len = chunk.len();
            self.call(POKE, &memory(addr, len, chunk), 0)?;
            if self.call(PEEK, &memory(addr, len, &[]), len)? != chunk {
                return Err("text readback mismatch".into());
            }
        }
        let answer = self.execute(data.len() as u64, CODE + (COUNT.len() as u64 - 1) * 4)?;
        let counts = (answer as u32, (answer >> 32) as u32);
        if counts != (text.chars().count() as u32, text.lines().count() as u32) {
            return Err("guest text counts disagree with input".into());
        }
        Ok(counts)
    }
}

pub fn stats(target: Command, listener: Option<TcpListener>) -> Result<()> {
    let backend = if listener.is_some() { "RV64" } else { "Hosted" };
    #[cfg(windows)]
    let target = {
        use std::os::windows::process::CommandExt;
        let mut child = target;
        child.creation_flags(0x08000000); // CREATE_NO_WINDOW, also for the gate or QEMU.
        child
    };
    let mut operator = Operator::connect(target, listener)?;
    operator.install(&COUNT)?;
    let mut input = io::stdin().lock();
    let mut out = io::stdout().lock();
    writeln!(
        out,
        "text-stats/1 {LIMIT} {backend} gate {} / {} hart(s)",
        operator.version, operator.harts
    )?;
    out.flush()?;
    let mut data = vec![0; LIMIT];
    let mut header = [0; 8];
    for expected in 1..=u32::MAX {
        if input.read(&mut header[..1])? == 0 {
            break;
        }
        input.read_exact(&mut header[1..])?;
        let seq = u32::from_le_bytes(header[..4].try_into()?);
        let len = u32::from_le_bytes(header[4..].try_into()?) as usize;
        if seq != expected || len > LIMIT {
            return Err("invalid text request".into());
        }
        input.read_exact(&mut data[..len])?;
        let (chars, lines) = operator.count_text(&data[..len])?;
        writeln!(out, "{seq} {len} {chars} {lines}")?;
        out.flush()?;
    }
    Ok(())
}
