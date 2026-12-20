"""GDB Remote Serial Protocol client — the M0 control channel.

PLAN.md §2 M0 item 3: "minimal RSP client ... No gdb dependency."  At M0 there
is no machine-side code at all, so *every* verb is an RSP operation against
QEMU's gdbstub: `peek` is `m`, `poke` is `M`, `regs` is `g`/`p`, `run` is `P` +
`vCont;c`, `park` is a raw 0x03 interrupt.  A silently wrong client here would
poison every measurement downstream, so this module handles the protocol's ugly
corners explicitly rather than papering over them: run-length encoding,
`}`-escaping in both directions, `PacketSize` clamping, multi-reply thread
enumeration, `qXfer` continuation with recursive `<xi:include>`, and stop
replies that arrive *between* two unrelated commands.

Empirically established against QEMU 10.1.0 and 10.2.1 `-M virt`
----------------------------------------------------------------
(Re-verify if surprised.)  `qSupported` answers `PacketSize=<n>;
qXfer:features:read+;vContSupported+;multiprocess+`.  `<n>` is **not** stable
across QEMU releases — 10.1.0 answers `1000`, 10.2.1 answers `20020` — which is
exactly why the negotiated value is read from the reply and never assumed.
`vCont?` answers `vCont;c;C;s;S` — note the absence of `t` and `r`.  No
`QStartNoAckMode`, so every packet is acknowledged.

Thread ids come back **zero-padded** (`p01.01`, not `p1.1`) while the stub
accepts either form.  `RspClient` normalises everything it returns to the
canonical unpadded `p1.N`, so callers can compare ids as strings.  Hart *n* is
thread `p1.{n+1}`; `threads` is in hart order.

This build does **not** run-length-encode its replies (a 33-register `g` reply
comes back as 528 literal `0` characters).  RLE decoding is implemented anyway
— it is legal at any time, costs nothing, and a future QEMU turning it on must
not silently corrupt a memory read.

`g` returns only the 33 core registers (x0..x31, pc).  The FPU, `priv` and the
CSR block are *coprocessor* features: reachable by `p`/`P` at the register
numbers the target description assigns, but absent from `g`.  So `read_all()`
is deliberately "as many registers as the reply covers", not "every register in
the map".

The binary `X` write packet is **not implemented** by this stub: `X0,0:`
answers with the empty packet.  `write_mem` probes once and falls back to `M`.

**`vCont;c:p1.N` resumes ONLY that vCPU — but only under multi-threaded TCG.**
Measured, not assumed.  Four harts were parked in distinct increment loops,
each incrementing its own counter word in RAM, and one thread was resumed for
300 ms:

    accel            resume       counters after 0.3 s
    -----------      ---------    ---------------------------------
    tcg,thread=multi vCont;c:p1.2 [0, 187662937, 0, 0]   <- per-vCPU
    tcg,thread=multi vCont;c      [22941671, 23331522, 24280387, 24481072]
    tcg,thread=single vCont;c:p1.2 [0, 0, 0, 0]          <- NOTHING RAN
    tcg,thread=single vCont;c:p1.1 [185236509, 0, 0, 0]  <- hart 0 works
    tcg,thread=single vCont;c      [29592350, 29397112, 80490684, 67226844]

So under the **round-robin scheduler** — which `-icount` silently forces
("No MTTCG when icount is enabled") — a `vCont` whose thread set excludes the
*first* vCPU never advances at all, and `vCont;s:pN` on a non-first hart never
even returns a stop reply.  It is not slow; it is zero instructions, still zero
after five seconds.  A resume set that *includes* hart 0 works
(`vCont;c:p1.1;c:p1.2` advanced both).  This is why `MachineConfig.icount_shift`
defaults to `None`: deterministic virtual time and per-hart `run`/`park` cannot
both be had on this build, and a `run(hart=2)` that silently does nothing is
exactly the kind of lie that would poison every M0 measurement.

The converse is *not* symmetric and matters just as much: when any one vCPU
stops — breakpoint, step completion, or the raw 0x03 interrupt — QEMU stops the
**whole** VM.  A breakpoint on hart 3 therefore parks hart 1 as a side effect,
and the stop reply names only the hart that caused it.  A caller that wants the
others running again must re-issue `vCont` for them.

Worse, **while the VM runs the stub is deaf**: QEMU's `gdb_read_byte` turns any
byte received in the running state into `vm_stop(PAUSED)` and consumes it, so a
`$m...#` sent to a running machine gets no reply *and* silently pauses it.
Only the bare 0x03 is safe.  `RspClient` therefore refuses commands between
`cont()` and the stop reply (`RspBusy`) rather than wedging; `resync()` is the
documented escape hatch for an asynchronous stop. Ordinary command replies
carry no request id. Losing one ends the connection, since a later packet
could otherwise be mistaken for the answer to a different request.

Stop replies observed (`T` packets, no `core:` key, no register values):
  * initial state:          `T05thread:p01.01;`   signal 5 (SIGTRAP)
  * raw 0x03 interrupt:     `T02thread:p01.01;`   signal 2 (SIGINT)
  * software breakpoint:    `T05thread:p01.03;`   signal 5 (SIGTRAP)
  * single-step completion: `T05thread:p01.01;`   signal 5 (SIGTRAP)
So an interrupt is distinguishable from a breakpoint by the **signal number**
(2 vs 5) — but a breakpoint is *not* distinguishable from a completed step by
the packet alone.  QEMU never sends the `swbreak:`/`hwbreak:` keys even after
`swbreak+;hwbreak+` is offered, so `StopReply.reason` is `None` on this
backend; callers must compare the reported pc against their own breakpoint
list.  A trap inside the guest is not a stop at all — the guest just enters
`mtvec` — which is why M0's trap catcher is a breakpoint on the trap vector.

CSRs are readable and writable **per hart** with `p`/`P` after `Hg p1.N`:
`mhartid` reads back 0, 1, 2, 3 on the four threads, and `priv`, `mcause`,
`mepc`, `mtval`, `mstatus`, `satp` all answer.  Their register numbers come
from `riscv-csr.xml` / `riscv-64bit-virtual.xml` and are *large* (`mcause` is
900, `mhartid` 3926), so they must be looked up by name — never hardcoded.
A register number the CPU does not implement answers `E14`, as does a read of
unmapped memory.
"""

from __future__ import annotations

import logging
import re
import socket
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

#: Characters a binary payload must escape with `}` (XOR 0x20).  `*` is in the
#: list because the receiving end would otherwise read it as a repeat count.
_ESCAPE = b"#$}*"
_ESC = 0x7D

#: Bounded retransmission.  A wire this short either works or is broken; a
#: retry loop that never gives up would turn a dead QEMU into a hung harness.
_MAX_RETRIES = 5

_STOP_PREFIXES = b"STWX"

_REASON_KEYS = frozenset({
    "swbreak", "hwbreak", "watch", "rwatch", "awatch",
    "replaylog", "fork", "vfork", "vforkdone", "exec", "create",
})

_HEXDIGITS = frozenset(b"0123456789abcdefABCDEF")


class RspError(Exception):
    """The stub refused, or the wire misbehaved."""


class RspUnsupported(RspError):
    """The stub answered with the empty packet: it does not know this request.

    Distinct from `RspError` on purpose (spec A1): "unsupported" is a fact
    about the backend that the transcript must record as such, while `E xx` is
    a failure of a request the backend *does* understand.
    """


class RspTimeout(RspError):
    """No reply within the deadline."""


class RspBusy(RspError):
    """A command was issued while the machine was running.

    QEMU's gdbstub consumes any byte it receives in the running state and
    pauses the VM instead of answering, so the request would be lost *and* the
    machine would stop behind the caller's back.  Refusing is the only honest
    option: park first, or call `resync()`.
    """


@dataclass(frozen=True)
class RegInfo:
    """One entry of the target description, in the stub's own numbering."""

    name: str
    regnum: int
    bitsize: int
    group: str = ""


@dataclass
class StopReply:
    """Why the machine stopped, as the stub described it.

    `values` keeps every `key:value` pair of the `T` packet verbatim
    (including hex register numbers) so a caller can mine keys this client
    does not model, rather than being limited to what was foreseen here.
    """

    signal: int
    thread: str | None = None
    reason: str | None = None
    values: dict[str, str] = field(default_factory=dict)
    exited: bool = False
    exit_code: int = 0

    @property
    def hart(self) -> int | None:
        """Hart index of the reporting thread, or None if it named no thread."""
        if self.thread is None:
            return None
        return thread_to_hart(self.thread)


# --------------------------------------------------------------------------
# Pure functions.  Separated out so tests can exercise the protocol's nastier
# transforms without a socket, and so the transforms have exactly one home.
# --------------------------------------------------------------------------


def checksum(payload: bytes) -> int:
    """The RSP checksum: plain modulo-256 sum.  Not integrity, just framing."""
    return sum(payload) & 0xFF


def frame(payload: bytes) -> bytes:
    """Wrap a payload as `$payload#cs`."""
    return b"$" + payload + b"#" + b"%02x" % checksum(payload)


def rle_decode(data: bytes) -> bytes:
    """Expand GDB run-length encoding: `c*n` is `c` repeated `ord(n)-29` more.

    Applied at the framing layer, before any binary unescaping, because that is
    where GDB applies it (`remote.c:read_frame`) — the checksum covers the
    *encoded* bytes, so decoding order is not a matter of taste.
    """
    if b"*" not in data:
        return data
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        c = data[i]
        if c != 0x2A:  # '*'
            out.append(c)
            i += 1
            continue
        if not out:
            raise RspError("run-length prefix with no preceding character")
        if i + 1 >= n:
            raise RspError("truncated run-length escape")
        repeat = data[i + 1] - 29
        if repeat < 1:
            raise RspError(f"bad run-length count {data[i + 1]!r}")
        out.extend(bytes([out[-1]]) * repeat)
        i += 2
    return bytes(out)


def escape_binary(data: bytes) -> bytes:
    """Escape a payload for the binary `X` packet."""
    out = bytearray()
    for b in data:
        if b in _ESCAPE:
            out.append(_ESC)
            out.append(b ^ 0x20)
        else:
            out.append(b)
    return bytes(out)


def unescape_binary(data: bytes) -> bytes:
    """Undo `}`-escaping in a binary reply (`qXfer`, binary `m` variants)."""
    if _ESC not in data:
        return data
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b == _ESC:
            if i + 1 >= n:
                raise RspError("truncated escape at end of binary payload")
            out.append(data[i + 1] ^ 0x20)
            i += 2
        else:
            out.append(b)
            i += 1
    return bytes(out)


def normalise_thread(tid: str) -> str:
    """`p01.02` -> `p1.2`.  QEMU pads; the spec's canonical form does not.

    Comparing thread ids as strings is the only cheap way for callers to match
    a stop reply against a thread they resumed, so exactly one spelling has to
    leave this module.
    """
    tid = tid.strip()
    if not tid:
        raise RspError("empty thread id")
    if tid[0] == "p":
        pid, _, tail = tid[1:].partition(".")
        pid_v = int(pid, 16)
        if not tail:
            return f"p{pid_v:x}"
        # -1 means "all threads", 0 means "any thread"; both are signed.
        return f"p{pid_v:x}.{_signed_hex(tail)}"
    return _signed_hex(tid)


def _signed_hex(text: str) -> str:
    if text.startswith("-"):
        return "-" + format(int(text[1:], 16), "x")
    return format(int(text, 16), "x")


def thread_to_hart(tid: str) -> int:
    """Hart index of a thread id.  QEMU numbers harts 1-based inside a process."""
    tid = normalise_thread(tid)
    tail = tid.split(".")[-1].lstrip("p")
    return int(tail, 16) - 1


def hart_to_thread(hart: int, pid: int = 1) -> str:
    """The canonical thread id of a hart (inverse of `thread_to_hart`)."""
    return f"p{pid:x}.{hart + 1:x}"


def parse_stop_reply(payload: bytes) -> StopReply:
    """Turn `S05` / `T05thread:p01.02;` / `W00` / `X09` into a `StopReply`."""
    if not payload:
        raise RspError("empty stop reply")
    tag = payload[0:1]
    rest = payload[1:]
    if tag in (b"W", b"X"):
        code_hex = rest.split(b";", 1)[0] or b"0"
        code = int(code_hex, 16)
        return StopReply(signal=0 if tag == b"W" else code, exited=True,
                         exit_code=code, reason="exited" if tag == b"W" else "killed")
    if tag not in (b"S", b"T"):
        raise RspError(f"not a stop reply: {payload!r}")
    if len(rest) < 2:
        raise RspError(f"short stop reply: {payload!r}")
    signal = int(rest[:2], 16)
    values: dict[str, str] = {}
    thread: str | None = None
    reason: str | None = None
    if tag == b"T":
        for item in rest[2:].split(b";"):
            if not item:
                continue
            key, _, val = item.partition(b":")
            k = key.decode("ascii", "replace")
            v = val.decode("ascii", "replace")
            values[k] = v
            if k == "thread":
                thread = normalise_thread(v)
            elif k in _REASON_KEYS and reason is None:
                reason = k
    return StopReply(signal=signal, thread=thread, reason=reason, values=values)


def parse_target_xml(docs: dict[str, str], root_annex: str = "target.xml") -> list[RegInfo]:
    """Flatten a target description into an ordered register list.

    GDB numbers registers by document order, starting at 0, with an explicit
    `regnum=` attribute resetting the counter — the numbering is *not* stored
    anywhere else, so getting this wrong silently reads the wrong CSR.  QEMU
    splits its description across `<xi:include>`d annexes, which is why `docs`
    is a map of everything already fetched rather than one string.
    """
    regs: list[RegInfo] = []
    next_num = 0
    seen: set[str] = set()

    def walk(annex: str) -> None:
        nonlocal next_num
        if annex in seen:
            return  # a cyclic include is malformed; refuse to spin on it
        seen.add(annex)
        text = docs.get(annex)
        if text is None:
            log.warning("target description annex %r was never fetched", annex)
            return
        root = ET.fromstring(_prepare_xml(text))
        for el in root.iter():
            tag = el.tag.rpartition("}")[2]
            if tag in ("include", "xi-include"):
                href = el.get("href")
                if href:
                    walk(href)
            elif tag == "reg":
                name = el.get("name")
                if not name:
                    continue
                explicit = el.get("regnum")
                num = int(explicit, 0) if explicit else next_num
                next_num = num + 1
                regs.append(RegInfo(
                    name=name,
                    regnum=num,
                    bitsize=int(el.get("bitsize", "64"), 0),
                    group=el.get("group", "") or "",
                ))

    walk(root_annex)
    return regs


_XI_FIX = re.compile(r"(</?)xi:include\b")


def _prepare_xml(text: str) -> str:
    """Make a gdb target description parseable by ElementTree.

    The stub emits `<xi:include .../>` without ever declaring the `xi` prefix,
    which expat rejects outright.  Rewriting the prefix to a plain tag is a
    one-line fix that keeps the parser standard; descriptions that *do* declare
    the namespace still parse, and `parse_target_xml` matches both spellings.
    """
    return _XI_FIX.sub(r"\1xi-include", text)


# --------------------------------------------------------------------------
# The client
# --------------------------------------------------------------------------


class RspClient:
    """A synchronous RSP client over TCP.

    Single-threaded on purpose: the harness is the only thing driving the
    machine, and a background reader thread would buy nothing but races.  The
    one genuinely asynchronous event — a stop reply for a hart resumed earlier
    — is handled by queueing (`_stops`), not by concurrency.
    """

    def __init__(self, host: str, port: int, timeout: float = 10.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self.packet_size = 0x400
        self.features: dict[str, str] = {}
        self.xml: dict[str, str] = {}
        self.regs_by_num: dict[int, RegInfo] = {}
        self.regs_by_name: dict[str, RegInfo] = {}
        self.reg_order: list[RegInfo] = []
        self.console: list[bytes] = []
        self.last_stop: StopReply | None = None
        self._threads: list[str] = []
        self._buf = bytearray()
        self._stops: list[StopReply] = []
        self._selected: dict[str, str] = {}
        self._running = False
        self._has_x: bool | None = None

    # -- lifecycle ---------------------------------------------------------

    def connect(self) -> None:
        """Open the socket and complete the handshake.

        Order matters: `qSupported` first (it fixes `PacketSize`, which every
        later chunking decision depends on), then the target description, then
        the thread list, then `?` for the current stop state.
        """
        if self.sock is not None:
            raise RspError("already connected")
        self.packet_size = 0x400
        self.xml.clear()
        self.regs_by_name.clear()
        self.regs_by_num.clear()
        self.reg_order.clear()
        self._threads.clear()
        self.last_stop = None
        self._has_x = None
        self._buf.clear()
        self._stops.clear()
        self._selected.clear()
        self._running = False
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        try:
            self._handshake()
        except BaseException:
            self._disconnect()
            raise

    def close(self) -> None:
        """Detach and drop the socket.  Idempotent."""
        if self.sock is None:
            return
        try:
            self.sock.sendall(frame(b"D"))
        except OSError:
            pass
        self._disconnect()

    def _disconnect(self) -> None:
        """Discard an untrusted stream without sending another command."""
        self._running = False
        self._selected.clear()
        if self.sock is None:
            return
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None

    def __enter__(self) -> "RspClient":
        if self.sock is None:
            self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _handshake(self) -> None:
        offered = (b"qSupported:multiprocess+;swbreak+;hwbreak+;"
                   b"qRelocInsn+;vContSupported+;xmlRegisters=riscv")
        reply = self.cmd(offered)
        self.features = {}
        for item in reply.decode("ascii", "replace").split(";"):
            if not item:
                continue
            if "=" in item:
                k, _, v = item.partition("=")
                self.features[k] = v
            elif item[-1] in "+-?":
                self.features[item[:-1]] = item[-1]
            else:
                self.features[item] = "+"
        if "PacketSize" in self.features:
            try:
                self.packet_size = int(self.features["PacketSize"], 16)
            except ValueError:
                log.warning("unparseable PacketSize %r", self.features["PacketSize"])
        if self.features.get("qXfer:features:read") == "+":
            self._load_target_xml()
        self._threads = self._query_threads()
        try:
            self.last_stop = parse_stop_reply(self.cmd(b"?"))
        except RspError:
            if self.sock is None:
                raise
            self.last_stop = None

    # -- framing -----------------------------------------------------------

    def _sock(self) -> socket.socket:
        if self.sock is None:
            raise RspError("not connected")
        return self.sock

    def _fill(self, deadline: float | None) -> None:
        s = self._sock()
        if deadline is None:
            s.settimeout(self.timeout)
        else:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RspTimeout("deadline expired")
            s.settimeout(remaining)
        try:
            chunk = s.recv(65536)
        except socket.timeout as exc:
            raise RspTimeout("read timed out") from exc
        if not chunk:
            raise RspError("stub closed the connection")
        self._buf.extend(chunk)

    def _read_packet(self, deadline: float | None) -> bytes:
        """Read one `$...#cs`, NAK-and-retry on a bad checksum, return raw payload.

        "Raw" means run-length-decoded (framing) but *not* unescaped: only the
        caller knows whether its payload is binary.
        """
        for _ in range(_MAX_RETRIES):
            while True:
                start = self._buf.find(b"$")
                if start >= 0:
                    break
                # Stray acks or leftover junk before a packet: drop them, but
                # keep at most one byte in case a '$' is still on the wire.
                del self._buf[:]
                self._fill(deadline)
            if start:
                del self._buf[:start]
            while True:
                end = self._buf.find(b"#", 1)
                if end >= 0 and len(self._buf) >= end + 3:
                    break
                self._fill(deadline)
            payload = bytes(self._buf[1:end])
            got = bytes(self._buf[end + 1:end + 3])
            del self._buf[:end + 3]
            try:
                want = int(got, 16)
            except ValueError:
                want = -1
            if want != checksum(payload):
                log.warning("bad checksum on %r (%r)", payload[:32], got)
                self._sock().sendall(b"-")
                continue
            self._sock().sendall(b"+")
            return rle_decode(payload)
        raise RspError("too many corrupt packets from the stub")

    def _send_packet(self, payload: bytes, deadline: float, expect_ack: bool) -> None:
        """Transmit one packet, retransmitting while the stub NAKs."""
        pkt = frame(payload)
        s = self._sock()
        for _ in range(_MAX_RETRIES):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RspTimeout("deadline expired")
            s.settimeout(remaining)
            s.sendall(pkt)
            if not expect_ack:
                return
            ack = self._read_ack(deadline)
            if ack == b"+":
                return
            log.warning("stub NAKed %r, retransmitting", payload[:32])
        raise RspError(f"stub kept NAKing {payload[:32]!r}")

    def _read_ack(self, deadline: float) -> bytes:
        while True:
            while not self._buf:
                self._fill(deadline)
            b = self._buf[0:1]
            if b in (b"+", b"-"):
                del self._buf[:1]
                return bytes(b)
            if b == b"$":
                # Some stubs answer before acking.  Treat the packet as an
                # implicit ack; it will be picked up by the next read.
                return b"+"
            del self._buf[:1]  # noise on the wire

    @staticmethod
    def _is_console(payload: bytes) -> bool:
        """`O<hex>` is guest console output, not a reply.

        Unambiguous despite the `OK` collision: `K` is not a hex digit, and no
        hex reply can begin with `O`.
        """
        if len(payload) < 3 or payload[0:1] != b"O" or len(payload) % 2 == 0:
            return False
        return all(c in _HEXDIGITS for c in payload[1:])

    def _recv_reply(self, deadline: float | None = None) -> bytes:
        """Read the reply to the command just sent, stepping over asynchrony.

        Two kinds of packet can arrive first: `O` console output, and — because
        `cont()` and `wait_stop()` split one logical operation across two calls
        — the stop reply of a hart resumed earlier.  Both are queued, and the
        caller still gets its own answer.
        """
        while True:
            payload = self._read_packet(deadline)
            if self._is_console(payload):
                self.console.append(bytes.fromhex(payload[1:].decode("ascii")))
                continue
            if self._running and payload[0:1] in (b"S", b"T", b"W", b"X"):
                stop = parse_stop_reply(payload)
                self._running = False
                self.last_stop = stop
                self._stops.append(stop)
                continue
            return payload

    def _exchange(self, payload: bytes, *, expect_ack: bool = True,
                  resume: bool = False) -> bytes:
        # Only evaluate E xx or "unsupported" *after* a complete reply. Such
        # replies keep framing intact. An interrupted exchange, even Ctrl-C
        # between an ack and the response, leaves untagged bytes in flight.
        deadline = time.monotonic() + self.timeout
        try:
            self._send_packet(payload, deadline, expect_ack)
            if resume:
                self._running = True
                return b""
            return self._recv_reply(deadline)
        except socket.timeout as exc:
            self._disconnect()
            raise RspTimeout("send timed out") from exc
        except BaseException:
            self._disconnect()
            raise

    def cmd(self, payload: bytes, expect_ack: bool = True) -> bytes:
        """Send one packet and return its reply payload.

        `E xx` becomes `RspError`; the empty reply becomes `RspUnsupported`;
        everything else is returned verbatim (still escaped, if binary).
        """
        if isinstance(payload, str):  # tolerated: every call site is a literal
            payload = payload.encode("ascii")
        if self._running:
            raise RspBusy(
                f"cannot send {payload[:16]!r} while the machine is running; "
                "park it first (interrupt + wait_stop) or call resync()")
        reply = self._exchange(payload, expect_ack=expect_ack)
        if reply == b"":
            raise RspUnsupported(f"stub does not implement {payload[:24]!r}")
        _raise_if_error(reply, payload)
        return reply

    def cmd_raw(self, payload: bytes) -> bytes:
        """Like `cmd`, but hands back `E xx` and the empty reply untouched."""
        if self._running:
            raise RspBusy(f"cannot send {payload[:16]!r} while running")
        return self._exchange(payload)

    def resync(self, timeout: float = 2.0) -> StopReply | None:
        """Force the client and the stub back into a known stopped state.

        For the case where a `wait_stop` timed out but the machine really did
        stop (or really is still running), interrupt once more. Only a stop
        reply permits another command. A second timeout leaves us waiting.
        """
        self.interrupt()
        stop = self.wait_stop(timeout)
        self._selected.clear()
        return stop

    # -- capabilities ------------------------------------------------------

    def supports(self, feature: str) -> bool:
        return self.features.get(feature, "-") == "+"

    # -- threads -----------------------------------------------------------

    @property
    def threads(self) -> list[str]:
        """Thread ids in hart order: `threads[n]` is hart *n*."""
        return list(self._threads)

    def refresh_threads(self) -> list[str]:
        self._threads = self._query_threads()
        return self.threads

    def _query_threads(self) -> list[str]:
        """Enumerate threads.  QEMU answers **one id per reply**, so loop."""
        out: list[str] = []
        reply = self.cmd(b"qfThreadInfo")
        while True:
            if reply[0:1] == b"l":
                break
            if reply[0:1] != b"m":
                raise RspError(f"bad thread list reply {reply!r}")
            for item in reply[1:].split(b","):
                if item:
                    out.append(normalise_thread(item.decode("ascii")))
            reply = self.cmd(b"qsThreadInfo")
        return out

    def select(self, thread: str, op: str = "g") -> None:
        """`H<op><thread>`: bind subsequent register/memory ops to one hart.

        Cached, because `Hg` before every `p` would double the packet count of
        a register dump for no information gain.
        """
        if op not in ("g", "c"):
            raise ValueError(f"H operation must be 'g' or 'c', not {op!r}")
        if self._selected.get(op) == thread:
            return
        self.cmd(f"H{op}{thread}".encode("ascii"))
        self._selected[op] = thread

    def select_hart(self, hart: int, op: str = "g") -> None:
        """Convenience: select by hart index rather than by thread id."""
        self.select(self.thread_of(hart), op=op)

    def thread_of(self, hart: int) -> str:
        if 0 <= hart < len(self._threads):
            return self._threads[hart]
        raise RspError(f"no such hart {hart} (have {len(self._threads)})")

    # -- memory ------------------------------------------------------------

    def _max_read(self) -> int:
        # Reply is two hex characters per byte plus the frame; leave slack.
        return max(1, (self.packet_size - 8) // 2)

    def read_mem(self, addr: int, length: int) -> bytes:
        """Read physical memory (`m`), chunked to stay inside `PacketSize`."""
        out = bytearray()
        step = self._max_read()
        while len(out) < length:
            n = min(step, length - len(out))
            reply = self.cmd(b"m%x,%x" % (addr + len(out), n))
            data = bytes.fromhex(reply.decode("ascii"))
            if not data:
                raise RspError(f"empty memory read at 0x{addr + len(out):x}")
            out += data
            if len(data) < n:
                # A short read is legal; the stub stopped at a region edge.
                step = max(1, len(data))
        return bytes(out)

    def write_mem(self, addr: int, data: bytes) -> None:
        """Write physical memory, preferring the binary `X` packet.

        `X` halves the wire cost of a blob upload, but not every stub has it —
        the capability is probed once with the canonical zero-length write and
        cached, and `M` is the fallback.  Chunk sizes are computed from the
        *escaped* length, since escaping is what the stub's buffer sees.
        """
        if not data:
            return
        if self._binary_writes():
            self._write_mem_x(addr, data)
        else:
            self._write_mem_m(addr, data)

    def _binary_writes(self) -> bool:
        """Probe `X` once with the canonical zero-length write.

        QEMU 10.1.0 answers the empty packet — it has no `X` handler at all —
        so this is a genuine fallback path, not dead code.
        """
        if self._has_x is None:
            try:
                self.cmd(b"X0,0:")
                self._has_x = True
            except RspError:
                if self.sock is None:
                    raise
                self._has_x = False
        return self._has_x

    def _write_mem_x(self, addr: int, data: bytes) -> None:
        off = 0
        while off < len(data):
            head = b"X%x,%%x:" % (addr + off)
            budget = self.packet_size - len(head) - 24
            if budget < 2:
                raise RspError("negotiated PacketSize is too small for a write")
            chunk = bytearray()
            n = 0
            while off + n < len(data):
                enc = escape_binary(data[off + n:off + n + 1])
                if len(chunk) + len(enc) > budget:
                    break
                chunk += enc
                n += 1
            if n == 0:
                raise RspError("cannot fit a single byte in one X packet")
            self.cmd(b"X%x,%x:" % (addr + off, n) + bytes(chunk))
            off += n

    def _write_mem_m(self, addr: int, data: bytes) -> None:
        step = max(1, (self.packet_size - 40) // 2)
        for off in range(0, len(data), step):
            chunk = data[off:off + step]
            self.cmd(b"M%x,%x:" % (addr + off, len(chunk)) + chunk.hex().encode("ascii"))

    # -- registers ---------------------------------------------------------

    def regnum(self, name: str) -> int:
        """Register number of `name` in the stub's target description."""
        info = self.regs_by_name.get(name)
        if info is None:
            raise RspError(f"no register named {name!r} in the target description")
        return info.regnum

    def has_reg(self, name: str) -> bool:
        return name in self.regs_by_name

    def reg_bits(self, name: str) -> int:
        info = self.regs_by_name.get(name)
        if info is None:
            raise RspError(f"no register named {name!r}")
        return info.bitsize

    def read_reg(self, regnum: int) -> int:
        """`p<n>`.  A CSR the CPU does not implement answers `E xx` -> RspError."""
        reply = self.cmd(b"p%x" % regnum)
        return _hex_le_to_int(reply, regnum)

    def write_reg(self, regnum: int, value: int) -> None:
        info = self.regs_by_num.get(regnum)
        nbytes = ((info.bitsize if info else 64) + 7) // 8
        blob = (value & ((1 << (nbytes * 8)) - 1)).to_bytes(nbytes, "little")
        self.cmd(b"P%x=" % regnum + blob.hex().encode("ascii"))

    def read_reg_named(self, name: str) -> int:
        return self.read_reg(self.regnum(name))

    def write_reg_named(self, name: str, value: int) -> None:
        self.write_reg(self.regnum(name), value)

    def read_all(self) -> list[int]:
        """`g`, split by the target description.

        QEMU's `g` covers only the core feature (33 registers on rv64), so the
        result is as long as the reply allows — never padded with fictions.
        """
        reply = self.cmd(b"g")
        if b"x" in reply or b"X" in reply:
            raise RspError("unavailable registers in 'g'")
        if len(reply) % 2 or not all(c in _HEXDIGITS for c in reply):
            raise RspError("invalid register data in 'g'")
        blob = bytes.fromhex(reply.decode("ascii"))
        out: list[int] = []
        off = 0
        for info in self.reg_order:
            nbytes = (info.bitsize + 7) // 8
            if off == len(blob):
                break
            if off + nbytes > len(blob):
                raise RspError(f"truncated register {info.name} in 'g'")
            out.append(int.from_bytes(blob[off:off + nbytes], "little"))
            off += nbytes
        return out

    # -- execution ---------------------------------------------------------

    @property
    def running(self) -> bool:
        """True between a `cont`/`step` and the stop reply it will produce."""
        return self._running

    def cont(self, thread: str | None = None) -> None:
        """`vCont;c[:thread]` — resume, and return immediately.

        Does not wait: at M0 the mind pokes one hart and keeps talking to the
        others, so waiting here would serialise the whole workshop.
        """
        payload = b"vCont;c" + (b":" + thread.encode("ascii") if thread else b"")
        self._exchange(payload, resume=True)

    def step(self, thread: str | None = None) -> None:
        """`vCont;s[:thread]` — single instruction, still asynchronous."""
        payload = b"vCont;s" + (b":" + thread.encode("ascii") if thread else b"")
        self._exchange(payload, resume=True)

    def interrupt(self) -> None:
        """Send a bare 0x03.

        Not a packet: it has no `$`, no checksum and no ack.  Wrapping it would
        make the stub see a command called ETX and ignore it, which is exactly
        the failure mode that makes `park` look flaky.
        """
        self._sock().sendall(b"\x03")
        self._running = True

    def wait_stop(self, timeout: float | None = None) -> StopReply | None:
        """Wait for the next stop reply.  `None` on timeout, never an exception.

        A stop that arrived while another command was in flight is already in
        the queue and is returned without touching the socket.
        """
        if self._stops:
            return self._stops.pop(0)
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            try:
                payload = self._read_packet(deadline)
            except RspTimeout:
                return None
            if self._is_console(payload):
                self.console.append(bytes.fromhex(payload[1:].decode("ascii")))
                continue
            if payload[0:1] in (b"S", b"T", b"W", b"X"):
                stop = parse_stop_reply(payload)
                self._running = False
                self.last_stop = stop
                return stop
            log.warning("discarding %r while waiting for a stop reply", payload[:32])

    def stop_and_wait(self, timeout: float | None = None) -> StopReply | None:
        """Interrupt and collect the stop reply — `park`, in one call."""
        self.interrupt()
        return self.wait_stop(timeout)

    # -- breakpoints -------------------------------------------------------

    def insert_break(self, addr: int, kind: int = 4, hw: bool = False) -> None:
        """`Z0`/`Z1`.  `kind` is the instruction length RISC-V would trap on."""
        self.cmd(b"Z%d,%x,%x" % (1 if hw else 0, addr, kind))

    def remove_break(self, addr: int, kind: int = 4, hw: bool = False) -> None:
        self.cmd(b"z%d,%x,%x" % (1 if hw else 0, addr, kind))

    # -- target description ------------------------------------------------

    def _load_target_xml(self) -> None:
        self.xml = {}
        self._fetch_xml("target.xml")
        try:
            regs = parse_target_xml(self.xml)
        except ET.ParseError as exc:
            raise RspError(f"unparseable target description: {exc}") from exc
        self.reg_order = regs
        self.regs_by_num = {r.regnum: r for r in regs}
        # First spelling wins: aliases later in the description (QEMU lists
        # some CSRs twice) must not shadow the canonical register number.
        self.regs_by_name = {}
        for r in regs:
            self.regs_by_name.setdefault(r.name, r)

    def _fetch_xml(self, annex: str) -> None:
        """Fetch one annex, then every annex it includes, depth first."""
        if annex in self.xml:
            return
        text = self.qxfer("features", annex).decode("utf-8", "replace")
        self.xml[annex] = text
        for href in re.findall(r'<xi:include\s+href="([^"]+)"', text):
            self._fetch_xml(href)

    def qxfer(self, obj: str, annex: str = "") -> bytes:
        """Read a whole `qXfer` object, following `m`/`l` continuation.

        The offset advances by *decoded* length: `}`-escaping is a transport
        detail and the object's own byte offsets know nothing about it.
        """
        out = bytearray()
        chunk = max(64, self.packet_size - 32)
        while True:
            reply = self.cmd(b"qXfer:%s:read:%s:%x,%x"
                             % (obj.encode("ascii"), annex.encode("ascii"),
                                len(out), chunk))
            marker, body = reply[0:1], unescape_binary(reply[1:])
            if marker not in (b"m", b"l"):
                raise RspError(f"bad qXfer reply {reply[:32]!r}")
            out += body
            if marker == b"l":
                return bytes(out)
            if not body:
                raise RspError("qXfer made no progress")


def _raise_if_error(reply: bytes, request: bytes) -> None:
    if (len(reply) == 3 and reply[0:1] == b"E"
            and all(c in _HEXDIGITS for c in reply[1:])):
        raise RspError(f"{request[:24].decode('ascii', 'replace')} -> "
                       f"error {reply[1:].decode('ascii')}")
    if reply.startswith(b"E ") or (reply.startswith(b"E") and b"." in reply):
        raise RspError(f"{request[:24].decode('ascii', 'replace')} -> "
                       f"{reply.decode('ascii', 'replace')}")


def _hex_le_to_int(reply: bytes, regnum: int) -> int:
    if b"x" in reply or b"X" in reply:
        raise RspError(f"register {regnum} is unavailable on this hart")
    try:
        raw = bytes.fromhex(reply.decode("ascii"))
    except ValueError as exc:
        raise RspError(f"bad register reply {reply!r}") from exc
    return int.from_bytes(raw, "little")
