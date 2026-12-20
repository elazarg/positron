use positron::wire::*;
use std::{
    io::{Read, Write},
    process::{Command, Stdio},
};

#[test]
fn golden_frame_and_resynchronization() {
    // cmd_peek in the workshop reads the staged 29-byte hello line.
    let mut body = [0; 12];
    put64(&mut body, 0, 0x8010_3000);
    put32(&mut body, 8, 29);
    let mut packet = header(CMD, positron::PEEK, 1, &body).to_vec();
    packet.extend(body);
    let hex = packet
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>();
    let expected = format!("\"hex\": \"{hex}\",");
    assert!(include_str!("../../tests/data/golden_frames.json")
        .lines()
        .any(|line| line.trim() == expected));
    let mut bad = packet.clone();
    bad[16] ^= 1;
    let mut decoder = Decoder::new();
    for &b in b"noiseP".iter().chain(&bad).chain(&packet[..31]) {
        decoder.push(b);
        assert!(decoder.next_frame().is_none());
    }
    decoder.push(packet[31]);
    let f = decoder.next_frame().unwrap();
    assert_eq!((f.op, f.tag, decoder.bad_crc), (1, 1, 1));
    assert_eq!(decoder.body(&f), body);
}

#[test]
fn binary_service_preserves_tags_and_memory_after_refusal() {
    use positron::*;
    let mut child = Command::new(env!("CARGO_BIN_EXE_positron"))
        .arg("gate")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut out = child.stdin.take().unwrap();
    let mut input = child.stdout.take().unwrap();
    let mut read = || {
        let mut header = [0; HEADER_LEN];
        input.read_exact(&mut header).unwrap();
        let mut b = vec![0; get32(&header, 12) as usize];
        input.read_exact(&mut b).unwrap();
        let fields = (header[5], get16(&header, 6), get32(&header, 8));
        assert_eq!(header, wire::header(fields.0, fields.1, fields.2, &b));
        (fields, b)
    };
    assert_eq!(read().0, (EVENT, EV_HELLO, 0));
    let mut cmd = |tag, op, body: &[u8], kind, status| {
        out.write_all(&header(CMD, op, tag, body)).unwrap();
        out.write_all(body).unwrap();
        let (got, data) = read();
        assert_eq!(got, (kind, status, tag));
        data
    };
    let mut data = [0; 16];
    put64(&mut data, 0, 0x80200000);
    put32(&mut data, 8, 4);
    data[12..].copy_from_slice(b"gate");
    cmd(1, POKE, &data, REPLY, POKE);
    cmd(2, POKE, &data[..15], NAK, NAK_BAD_LENGTH);
    assert_eq!(cmd(3, PEEK, &data[..12], REPLY, PEEK), b"gate");
    put64(&mut data, 0, u64::MAX);
    cmd(4, POKE, &data, NAK, NAK_ACCESS_FAULT);
    cmd(5, PEEK, &data[..12], NAK, NAK_ACCESS_FAULT);
    cmd(6, ACTIVATE, &[], NAK, NAK_UNKNOWN_VERB);
    cmd(7, REGS, &1u32.to_le_bytes(), NAK, NAK_BAD_HART);
    drop(out);
    assert!(child.wait().unwrap().success());
}

#[test]
fn shell_runs_the_documented_guest_program() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_positron"))
        .arg("shell")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(b"sum 42\npeek 80201000 8\nrun 02a00513 00100073\nregs\npark-loop\nquit\n")
        .unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(
        output.status.success() && output.stderr.is_empty(),
        "{output:?}"
    );
    let log = String::from_utf8(output.stdout).unwrap();
    for expected in [
        "sum 1..42 = 903",
        "[87, 03, 00, 00, 00, 00, 00, 00]",
        "x10 000000000000002a",
        "pc  0000000080200004",
    ] {
        assert!(log.contains(expected), "{log}");
    }
    assert_eq!(log.matches("Recovered control").count(), 2);
}

#[test]
fn text_service_reuses_gate_and_rejects_invalid_requests() {
    fn request(seq: u32, len: u32, data: &[u8]) -> Vec<u8> {
        [seq.to_le_bytes().as_slice(), &len.to_le_bytes(), data].concat()
    }
    fn run(input: &[u8], success: bool) -> String {
        let mut child = Command::new(env!("CARGO_BIN_EXE_positron"))
            .arg("stats")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        child.stdin.take().unwrap().write_all(input).unwrap();
        let output = child.wait_with_output().unwrap();
        assert_eq!(output.status.success(), success);
        String::from_utf8(output.stdout)
            .unwrap()
            .strip_prefix("text-stats/1 65536 Hosted gate 1 / 1 hart(s)\n")
            .unwrap()
            .to_owned()
    }
    let mut data = request(1, 6, "a\n€\n".as_bytes());
    data.extend(request(2, 0, b""));
    assert_eq!(run(&data, true), "1 6 4 2\n2 0 0 0\n");
    for bad in [
        request(2, 0, b""),
        request(1, 65537, b""),
        request(1, 1, &[0xff]),
        request(1, 2, b"a"),
        vec![1, 0],
    ] {
        assert_eq!(run(&bad, false), "");
    }
}
