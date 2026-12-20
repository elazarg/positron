//! Operator service. Only the PXPT byte stream crosses the process boundary.
use crate::{frames, send, Packet, Result};
use positron::{wire::*, *};
use std::{
    io::{self, Write},
    process::{Child, Command, Stdio},
    sync::mpsc::Receiver,
    time::{Duration, Instant},
};

mod stats;
pub use stats::stats;

const CODE: u64 = 0x8020_0000;
const OUTPUT: u64 = CODE + 4096;
// addi a0,zero,0; beq a1,zero,done; add a0,a0,a1; addi a1,a1,-1;
// jal zero,loop; done: sd a0,0(a2); ebreak
const SUM: [u32; 7] = [
    0x513, 0x00058863, 0x00b50533, 0xfff58593, 0xff5ff06f, 0x00a63023, 0x00100073,
];

// Own the child as soon as spawn succeeds. Socket setup and HELLO can
// both fail before there is a connected operator to clean up after them.
struct Target(Child);
impl Drop for Target {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[cfg(all(test, target_os = "linux"))]
#[test]
fn failed_setup_reaps_the_child_before_returning() {
    let mut id = None;
    let failed = (|| -> io::Result<()> {
        let mut target = Target(Command::new("sleep").arg("30").spawn()?);
        id = Some(target.0.id());
        assert!(target.0.try_wait()?.is_none());
        Err(io::Error::other("simulated socket setup failure"))
    })();
    assert!(failed.is_err());
    assert!(!std::path::Path::new(&format!("/proc/{}", id.unwrap())).exists());
}

struct Operator {
    _target: Target,
    input: Receiver<Packet>,
    out: Box<dyn Write>,
    tag: u32,
    hart: u32,
    version: u16,
    harts: u32,
    console: bool,
}
impl Operator {
    fn connect(mut target: Command, listener: Option<std::net::TcpListener>) -> Result<Self> {
        let (child, input, out): (Target, _, Box<dyn Write>) = if let Some(socket) = listener {
            socket.set_nonblocking(true)?;
            let mut child = Target(target.spawn()?);
            let start = Instant::now();
            let stream = loop {
                match socket.accept() {
                    Ok((stream, _)) => break stream,
                    Err(e)
                        if e.kind() == io::ErrorKind::WouldBlock
                            && start.elapsed() < Duration::from_secs(8) =>
                    {
                        if let Some(status) = child.0.try_wait()? {
                            return Err(format!("QEMU exited {status}").into());
                        }
                        std::thread::sleep(Duration::from_millis(10));
                    }
                    Err(e) => return Err(e.into()),
                }
            };
            stream.set_nonblocking(false)?;
            stream.set_nodelay(true)?;
            (child, frames(stream.try_clone()?, true), Box::new(stream))
        } else {
            let mut child = Target(
                target
                    .stdin(Stdio::piped())
                    .stdout(Stdio::piped())
                    .spawn()?,
            );
            let input = frames(child.0.stdout.take().unwrap(), true);
            let out = child.0.stdin.take().unwrap();
            (child, input, Box::new(out))
        };
        let mut op = Self {
            _target: child,
            input,
            out,
            tag: 0,
            hart: 0,
            version: 0,
            harts: 0,
            console: false,
        };
        let (frame, hello) = op.packet()?;
        if frame.kind != EVENT
            || frame.op != EV_HELLO
            || hello.len() != 48
            || get16(&hello, 0) != PROTO_VERSION as u16
            || get32(&hello, 4) == 0
        {
            return Err("expected a PXPT v2 HELLO".into());
        }
        op.hart = get32(&hello, 8);
        op.version = get16(&hello, 2);
        op.harts = get32(&hello, 4);
        if op.hart >= op.harts {
            return Err("invalid boot hart".into());
        }
        let (reply, detail) = op.request(POKE, &memory(get64(&hello, 16), 1, &[0]))?;
        if reply.kind != NAK || reply.op != NAK_GATE_RANGE || detail != hello[16..24] {
            return Err("gate protection check failed".into());
        }
        Ok(op)
    }
    fn describe(&self) {
        println!(
            "POSITRON  /  PXPT v2  /  gate {}  /  {} hart(s)",
            self.version, self.harts
        );
    }
    fn packet(&self) -> Result<Packet> {
        Ok(self.input.recv_timeout(Duration::from_secs(8))?)
    }
    fn request(&mut self, op: u16, body: &[u8]) -> Result<Packet> {
        self.tag = self.tag.checked_add(1).ok_or("tag exhausted")?;
        send(&mut self.out, CMD, op, self.tag, body)?;
        // A program started at the console can trap while the operator
        // is waiting for input. Its event precedes the next reply.
        let (f, b) = loop {
            let (f, b) = self.packet()?;
            if self.console && f.kind == EVENT && f.op == EV_TRAP && b.len() == 32 + SNAPSHOT_LEN {
                println!(
                    "Trap {} at {:#x}, value {:#x}",
                    get64(&b, 8),
                    get64(&b, 24),
                    get64(&b, 16)
                );
                continue;
            }
            break (f, b);
        };
        if f.tag != self.tag || !(f.kind == NAK || (f.kind == REPLY && f.op == op)) {
            return Err(format!(
                "unexpected frame kind {} op {:#x} tag {}",
                f.kind, f.op, f.tag
            )
            .into());
        }
        Ok((f, b))
    }
    fn call(&mut self, op: u16, body: &[u8], len: usize) -> Result<Vec<u8>> {
        let (f, b) = self.request(op, body)?;
        if f.kind == NAK {
            return Err(format!("verb {op} refused, reason {}, detail {b:02x?}", f.op).into());
        }
        if b.len() != len {
            return Err(format!("expected {len} bytes, got {}", b.len()).into());
        }
        Ok(b)
    }
    fn install(&mut self, code: &[u32]) -> Result<()> {
        let bytes: Vec<u8> = code.iter().flat_map(|v| v.to_le_bytes()).collect();
        self.call(POKE, &memory(CODE, bytes.len(), &bytes), 0)?;
        if self.call(PEEK, &memory(CODE, bytes.len(), &[]), bytes.len())? != bytes {
            return Err("program readback mismatch".into());
        }
        Ok(())
    }
    fn run(&mut self, n: u64) -> Result<()> {
        let mut body = [0; 56];
        put32(&mut body, 0, self.hart);
        put16(&mut body, 6, 3);
        for (i, (reg, value)) in [(32, CODE), (11, n), (12, OUTPUT)].into_iter().enumerate() {
            put16(&mut body, 8 + 16 * i, reg);
            put64(&mut body, 16 + 16 * i, value);
        }
        self.call(RUN, &body, 0)?;
        Ok(())
    }
    fn snapshot(&mut self, op: u16) -> Result<Vec<u8>> {
        self.call(op, &self.hart.to_le_bytes(), SNAPSHOT_LEN)
    }
    // Both workloads leave their answer in a0 and the output word, then break.
    fn execute(&mut self, n: u64, breakpoint: u64) -> Result<u64> {
        self.call(POKE, &memory(OUTPUT, 8, &[0xff; 8]), 0)?;
        self.run(n)?;
        let (f, trap) = self.packet()?;
        if f.kind != EVENT
            || f.op != EV_TRAP
            || trap.len() != 32 + SNAPSHOT_LEN
            || get32(&trap, 0) != self.hart
            || get64(&trap, 8) != 3
            || get64(&trap, 24) != breakpoint
        {
            return Err(format!(
                "expected breakpoint, got op {} with {:02x?}",
                f.op,
                &trap[..trap.len().min(32)]
            )
            .into());
        }
        let regs = self.snapshot(REGS)?;
        let parked = self.snapshot(PARK)?;
        let ram = self.call(PEEK, &memory(OUTPUT, 8, &[]), 8)?;
        let answer = get64(&ram, 0);
        if [get64(&trap, 32 + 80), get64(&regs, 80), get64(&parked, 80)] != [answer; 3] {
            return Err("trap, registers and RAM disagree".into());
        }
        Ok(answer)
    }
    fn sum(&mut self, n: u64) -> Result<u64> {
        self.install(&SUM)?;
        let expected = n * (n + 1) / 2;
        if self.execute(n, CODE + 24)? != expected {
            return Err("unexpected sum".into());
        }
        println!("sum 1..{n} = {expected}  /  breakpoint, registers and RAM verified");
        Ok(expected)
    }
    fn reclaim(&mut self) -> Result<()> {
        self.install(&[0x6f])?; // jal zero,0
        self.run(0)?;
        let regs = self.snapshot(PARK)?;
        if get64(&regs, 256) != CODE {
            return Err("unexpected parked PC".into());
        }
        println!("Recovered control of a looping program.");
        Ok(())
    }
}

fn memory(addr: u64, len: usize, data: &[u8]) -> Vec<u8> {
    let mut b = vec![0; 12];
    put64(&mut b, 0, addr);
    put32(&mut b, 8, len as u32);
    b.extend_from_slice(data);
    b
}

#[cfg(windows)]
pub fn display(target: Command, once: bool) -> Result<()> {
    let mut op = Operator::connect(target, None)?;
    op.describe();
    crate::windows::show(|n| op.sum(n), once)
}

pub fn operate(
    target: Command,
    listener: Option<std::net::TcpListener>,
    interactive: bool,
) -> Result<()> {
    let mut op = Operator::connect(target, listener)?;
    op.console = interactive;
    op.describe();
    op.sum(100)?;
    op.reclaim()?;
    op.sum(10)?;
    if !interactive {
        return Ok(());
    }
    println!("\nCommands   sum N    regs    park-loop    help    quit");
    println!("Try   run 02a00513 00100073   then   regs");
    loop {
        print!("positron> ");
        io::stdout().flush()?;
        let mut line = String::new();
        if io::stdin().read_line(&mut line)? == 0 {
            break;
        }
        let words = line.split_whitespace().collect::<Vec<_>>();
        if matches!(words.as_slice(), ["quit" | "exit"]) {
            break;
        }
        if let Err(e) = command(&mut op, &words) {
            eprintln!("{e}");
        }
    }
    Ok(())
}

fn hex(s: &str) -> Result<u64> {
    Ok(u64::from_str_radix(s.trim_start_matches("0x"), 16)?)
}

const HELP: &str = "run WORD...   install hexadecimal RV64 words at 80200000 and start
park          stop execution and show the PC
regs          show a stopped context
peek ADDR N   show 1..256 bytes at a hexadecimal address
poke ADDR B... write hexadecimal bytes in guest RAM
sum N         install the summation example for 0..100000
park-loop     demonstrate recovery from an infinite loop
quit          close this session";

fn command(op: &mut Operator, words: &[&str]) -> Result<()> {
    match words {
        ["help"] => println!("{HELP}"),
        ["park"] => println!("Parked at {:#x}", get64(&op.snapshot(PARK)?, 256)),
        ["peek", address, count] => {
            let n = count.parse::<usize>()?;
            if !(1..=256).contains(&n) {
                return Err("choose a byte count from 1 to 256".into());
            }
            let bytes = op.call(PEEK, &memory(hex(address)?, n, &[]), n)?;
            for row in bytes.chunks(16) {
                println!("{row:02x?}");
            }
        }
        ["poke", address, data @ ..] if !data.is_empty() && data.len() <= MAX_PAYLOAD => {
            let bytes = data
                .iter()
                .map(|s| Ok(u8::try_from(hex(s)?)?))
                .collect::<Result<Vec<_>>>()?;
            op.call(POKE, &memory(hex(address)?, bytes.len(), &bytes), 0)?;
            println!("Wrote {} bytes.", bytes.len());
        }
        ["run", code @ ..] if !code.is_empty() && code.len() <= MAX_PAYLOAD / 4 => {
            let program = code
                .iter()
                .map(|s| Ok(u32::try_from(hex(s)?)?))
                .collect::<Result<Vec<_>>>()?;
            op.snapshot(PARK)?;
            op.install(&program)?;
            op.run(0)?;
            println!("Started {} instructions at {CODE:#x}.", program.len());
        }
        ["regs"] => {
            let regs = op.snapshot(REGS)?;
            for i in (0..32).step_by(4) {
                for j in i..i + 4 {
                    print!("x{j:<2} {:016x}  ", get64(&regs, 8 * j));
                }
                println!();
            }
            println!("pc  {:016x}", get64(&regs, 256));
        }
        ["park-loop"] => {
            op.snapshot(PARK)?;
            op.reclaim()?;
        }
        ["sum", n] => match n.parse::<u64>() {
            Ok(v) if v <= 100000 => {
                op.snapshot(PARK)?;
                op.sum(v)?;
            }
            _ => println!("Choose an integer from 0 to 100000."),
        },
        [] => {}
        _ => println!("Enter help for commands."),
    }
    Ok(())
}
