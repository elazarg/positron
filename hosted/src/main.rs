//! One executable can serve PXPT on pipes or operate a gate in another process.
mod operator;
#[cfg(windows)]
#[path = "../../gate/x86/panel.rs"]
mod panel;
mod platform;
#[cfg(windows)]
mod windows;
use platform::Host;
use positron::{dispatch, wire::*};
use std::{
    env,
    io::{self, IsTerminal, Read, Write},
    process::Command,
    sync::mpsc,
    thread,
};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
type Packet = (Frame, Vec<u8>);

fn frames(mut input: impl Read + Send + 'static, skip_ticks: bool) -> mpsc::Receiver<Packet> {
    let (send, recv) = mpsc::sync_channel(16);
    thread::spawn(move || {
        let mut decoder = Decoder::new();
        let mut buf = [0; 4096];
        while let Ok(n) = input.read(&mut buf) {
            if n == 0 {
                break;
            }
            for &b in &buf[..n] {
                decoder.push(b);
                while let Some(f) = decoder.next_frame() {
                    // Keep draining the UART while a human is at the prompt.
                    if skip_ticks && f.kind == EVENT && f.op == EV_TICK {
                        continue;
                    }
                    if send.send((f, decoder.body(&f).to_vec())).is_err() {
                        return;
                    }
                }
            }
        }
    });
    recv
}

fn send(out: &mut impl Write, kind: u8, op: u16, tag: u32, body: &[u8]) -> io::Result<()> {
    out.write_all(&header(kind, op, tag, body))?;
    out.write_all(body)?;
    out.flush()
}

fn serve() -> Result<()> {
    let mut host = Host::new();
    let mut out = io::stdout().lock();
    send(&mut out, EVENT, EV_HELLO, 0, &host.hello())?;
    let input = frames(io::stdin(), false);
    let mut tx = [0; MAX_BODY];
    loop {
        if let Some(event) = host.quantum() {
            send(&mut out, EVENT, EV_TRAP, 0, &event)?;
        }
        let (f, body) = if host.running {
            match input.try_recv() {
                Ok(p) => p,
                Err(mpsc::TryRecvError::Empty) => continue,
                Err(_) => break,
            }
        } else if let Ok(p) = input.recv() {
            p
        } else {
            break;
        };
        match dispatch(&mut host, &f, &body, &mut tx) {
            Ok(r) => send(&mut out, REPLY, f.op, f.tag, &tx[..r.len])?,
            Err((reason, detail)) => send(&mut out, NAK, reason, f.tag, &detail.to_le_bytes())?,
        }
    }
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    if args == ["gate"] {
        return serve();
    }
    let mut target = Command::new(env::current_exe()?);
    target.arg("gate");
    #[cfg(windows)]
    if args == ["display"] || args == ["display-test"] {
        return operator::display(target, args[0] == "display-test");
    }
    let mut listener = None;
    let interactive = match args.first().map(String::as_str) {
        None => io::stdin().is_terminal(),
        Some("shell") if args.len() == 1 => true,
        Some("verify") if args.len() == 1 => false,
        Some("stats") if args.len() == 1 => return operator::stats(target, None),
        Some("rv64" | "rv64-shell" | "rv64-stats") if args.len() == 2 => {
            target = Command::new(
                env::var_os("QEMU_RISCV64").unwrap_or_else(|| "qemu-system-riscv64".into()),
            );
            // QEMU's Windows stdio backend loses binary input. Bind before boot
            // so the initial HELLO cannot disappear before connection.
            let socket = std::net::TcpListener::bind(("127.0.0.1", 0))?;
            let uart = format!("tcp:{}", socket.local_addr()?);
            listener = Some(socket);
            target.args([
                "-machine", "virt", "-m", "128M", "-smp", "2", "-display", "none", "-monitor",
                "none", "-serial", &uart, "-bios", "none", "-kernel", &args[1],
            ]);
            if args[0] == "rv64-stats" {
                // The operator owns stdio. The guest sees only the PXPT socket.
                target.stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null());
                return operator::stats(target, listener);
            }
            args[0] == "rv64-shell"
        }
        _ => {
            return Err(
                "usage: positron [shell | verify | stats | rv64-stats GATE_ELF | display (Windows) | gate | rv64 GATE_ELF | rv64-shell GATE_ELF]"
                    .into(),
            )
        }
    };
    operator::operate(target, listener, interactive)
}
