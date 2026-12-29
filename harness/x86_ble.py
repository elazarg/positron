"""Direct Bluetooth operator for the x86-ble image. Only live GATT needs Bleak."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hmac
import os
import re
import secrets
import shlex
import stat
import struct
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

SERVICE = "50520971-a03a-4323-b25a-df4384126201"
CHARACTERISTIC = SERVICE[:-1] + "2"
CHALLENGE = b"POS1\x02"
HEADER = struct.Struct("<IBBHHHI16s")
STATES = ("empty", "ready", "yielded", "halted", "fault", "waiting")
SYNC, BEGIN, APPEND, INSTALL, WRITE, READ, RUN, RESTART, TRY, CONFIRM, ABORT, WRITE_RUN = range(12)
PAD_UPDATE = 13
ATTEST = 14
PAD_REPORT = 15
UPLOAD = 512
PAD_VERSIONS = (b"PAD1", b"PAD2")
PAD_STATUS = (0, 1, 13, 15, UPLOAD)
DIAGNOSTICS = struct.Struct("<I16s16s13I")
LEGACY_TRIAL = struct.pack("<I", 2)
TRIAL_VERSION = struct.pack("<I", 3)
TRIAL_VERSIONS = (LEGACY_TRIAL, TRIAL_VERSION)
PROGRAM = struct.Struct("<II32s")
OUTCOMES = ("none", "confirmed", "aborted", "link down", "timeout", "fuel", "fault", "early I/O", "rekey")
OPS = (
    "halt",
    "set",
    "addi",
    "add",
    "sub",
    "mul",
    "xor",
    "load",
    "store",
    "jnz",
    "jz",
    "lt",
    "shl",
    "shr",
    "plot",
    "yield",
    "pci",
    "key",
    "putc",
    "screen",
    "span",
)


def assemble(source):
    """Two-pass assembler. Labels refer to instruction numbers."""
    lines, labels = [], {}
    for number, line in enumerate(source.splitlines(), 1):
        tokens = line.partition("#")[0].split()
        if not tokens:
            continue
        if tokens[0].endswith(":"):
            name = tokens.pop(0)[:-1]
            if not name.isidentifier() or name in labels:
                raise ValueError(f"Invalid or repeated label at line {number}")
            labels[name] = len(lines)
        if tokens:
            lines.append((number, tokens))
    if not 1 <= len(lines) <= 1024:
        raise ValueError("Expected 1 to 1024 instructions")

    def register(s):
        if s not in {f"r{i}" for i in range(16)}:
            raise ValueError("Invalid register")
        return int(s[1:])

    code = bytearray()
    for number, (name, *args) in lines:
        try:
            op = OPS.index(name)
            a = b = x = 0
            if name not in ("halt", "yield"):
                a = register(args.pop(0))
            if name in ("set", "shl", "shr", "jnz", "jz"):
                value = args.pop(0)
                if name in ("jnz", "jz"):
                    x = labels[value] if value in labels else int(value, 0)
                    if x >= len(lines):
                        raise ValueError("Branch outside program")
                else:
                    x = int(value, 0)
                    if name in ("shl", "shr") and x >= 32:
                        raise ValueError("Shift outside word")
            elif name not in ("halt", "yield", "key", "putc", "screen"):
                b = register(args.pop(0))
                if name in ("addi", "load", "store", "pci", "span"):
                    x = int(args.pop(0), 0)
                    if name == "span" and not 1 <= x <= 64:
                        raise ValueError("Invalid span length")
            if args or not 0 <= x <= 65535:
                raise ValueError("Bad operands")
            code.extend(struct.pack("<BBH", op, a * 16 + b, x))
        except (IndexError, ValueError) as exc:
            raise ValueError(f"Invalid instruction at line {number}: {name}") from exc
    return bytes(code)


def tag(key, data):
    return hmac.digest(key, data, "sha256")[:16]


def encode(key, seq, op, offset=0, data=b""):
    limit = UPLOAD if op in (BEGIN, APPEND, WRITE, WRITE_RUN, PAD_UPDATE) else 128
    if len(key) != 16 or len(data) > limit or not 0 <= offset <= 65535:
        raise ValueError("Bad key, block length or offset")
    body = struct.pack("<IBH", seq, op, offset) + data
    return body + tag(key, b"Q" + body)


def fragments(packet):
    for start in range(0, len(packet), 19):
        last = 128 if start + 19 >= len(packet) else 0
        yield bytes([last | start // 19]) + packet[start : start + 19]


@dataclass(frozen=True)
class State:
    next: int
    rejected: int
    state: str
    pc: int
    size: int
    staged: int
    value: int
    receipt: bytes
    data: bytes
    # Local delivery evidence. A PAD2 retry can recover the original
    # sample even if the device has since changed.
    retried_report: bool = False

    def __str__(self):
        return (
            f"next={self.next} {self.state} pc={self.pc} code={self.size} "
            f"staged={self.staged} r0={self.value}"
        )


def decode(key, request, reply):
    if not 48 <= len(reply) <= 176 or not hmac.compare_digest(
        tag(key, b"R" + request[-16:] + reply[:-16]), reply[-16:]
    ):
        raise ValueError("Unauthenticated or missing reply. Check the boot key")
    seq, rejected, state, pc, size, staged, value, receipt = HEADER.unpack_from(reply)
    if state >= len(STATES) or rejected > 1 or not seq:
        raise ValueError("Malformed state")
    return State(seq, rejected, STATES[state], pc, size, staged, value, receipt, reply[32:-16])


@dataclass(frozen=True)
class Program:
    pending: bool
    last_trial: str
    digest: bytes

    def __str__(self):
        status = "trial" if self.pending else "active"
        return f"{status} sha256={self.digest.hex()} last_trial={self.last_trial}"


def program_info(data):
    if len(data) != DIAGNOSTICS.size + PROGRAM.size or data[:4] not in TRIAL_VERSIONS:
        raise ValueError("Expected a version 2 or 3 program report")
    pending, outcome, digest = PROGRAM.unpack_from(data, DIAGNOSTICS.size)
    if pending > 1 or outcome >= len(OUTCOMES):
        raise ValueError("Invalid program status")
    return Program(bool(pending), OUTCOMES[outcome], digest)


class Operator:
    def __init__(self, transport, key):
        self.transport = transport
        self.key = key
        self.state = None
        self.retries = 0
        self._proof = None
        self._pad_version = None
        self.fast = self._probed = False

    async def request(self, op=SYNC, offset=0, data=b""):
        # A driver report may advance the device. On PAD2 it needs a
        # sequenced dispatch even when the caller only observes a page.
        if op == SYNC and offset not in PAD_STATUS:
            if self._pad_version is None:
                await self.request()
            if self._pad_version == b"PAD2":
                op, data = PAD_REPORT, secrets.token_bytes(16)
        # BlueZ can cache properties. Require a signed response to a fresh
        # challenge at the new offset before changing any write semantics.
        probe = (op == SYNC and offset == 0 and not self._probed
                 and getattr(self.transport, "can_stream", False))
        if probe:
            self._probed = True
            offset = UPLOAD
        if op == SYNC:
            seq, data = 0, secrets.token_bytes(16)
        else:
            if self.state is None:
                raise ValueError("Read status first")
            seq = self.state.next
        packet = encode(self.key, seq, op, offset, data)
        # A new connection does not authorize a new sequence for this action.
        # Keep retrying precisely this packet, including its authentication tag.
        # From dispatch until authentication we cannot trust the old NEXT.
        self.state = None
        if op != SYNC:
            self._proof = None
        for attempt in range(3):
            try:
                if attempt:
                    self.retries += 1
                    await self.transport.reconnect()
                raw = await self.transport.transfer(packet)
                break
            except (OSError, EOFError) as exc:
                if attempt == 2:
                    raise ConnectionError("Outcome unknown. Reconnect and inspect status") from exc
        if probe and not raw:
            return await self.request()  # Older loader with stale discovery metadata.
        state = decode(self.key, packet, raw)
        if attempt and op == PAD_REPORT:
            state = replace(state, retried_report=True)
        if state.rejected:
            if op == PAD_REPORT and state.next == seq + 1 and state.receipt == packet[-16:]:
                self.state = state
                raise ValueError(f"Driver rejected report after dispatch. {state}")
            if state.next == seq:
                self.state = state
            raise ValueError(f"Gate rejected command. {state}")
        if op != SYNC and (state.next != seq + 1 or state.receipt != packet[-16:]):
            raise ValueError("Receipt does not identify the request")
        self.state = state
        if op == SYNC and offset in (0, 1, UPLOAD) and state.data[:4] in PAD_VERSIONS:
            if self._pad_version and self._pad_version != state.data[:4]:
                self.state = None
                raise ValueError("Receiver protocol changed")
            self._pad_version = state.data[:4]
        if probe and state.data in TRIAL_VERSIONS:
            self.fast = self.transport.stream = True
        if op == ATTEST or (op == SYNC and offset == 1 and state.data[:4] == LEGACY_TRIAL):
            self._proof = raw[-16:]
        return state

    async def stage(self, code):
        if not 0 < len(code) <= 4096 or len(code) % 4:
            raise ValueError("Invalid program size")
        block = UPLOAD if self.fast else 128
        for pos in range(0, len(code), block):
            await self.request(APPEND if pos else BEGIN, pos, code[pos : pos + block])

    async def install(self, code):
        await self.stage(code)
        return await self.request(INSTALL, data=sha256(code).digest())

    async def program(self):
        version = (await self.request()).data
        if version not in TRIAL_VERSIONS:
            raise ValueError("This loader lacks recoverable RAM replacement")
        status = await self.request(offset=1)
        if status.data[:4] != version:
            raise ValueError("Diagnostic version changed")
        return program_info(status.data)

    async def attest(self):
        """Get the sequenced confirmation proof for a live v3 candidate."""
        state = await self.request(ATTEST, data=secrets.token_bytes(16))
        if state.data[:4] != TRIAL_VERSION or not program_info(state.data).pending:
            self._proof = None
            raise ValueError("Expected a pending version 3 trial")
        return state

    async def replace(self, code, expected):
        """Run a private startup slice and commit only a verified result."""
        if not 0 <= expected <= 0xFFFFFFFF:
            raise ValueError("Expected a 32-bit startup result")
        previous = await self.program()
        version = self.state.data[:4]
        if previous.pending or self.state.state == "waiting":
            raise ValueError("Finish the current trial or local input first")
        digest = sha256(code).digest()
        await self.stage(code)
        start = await self.request(TRY, data=digest)
        # A retried TRY can return a cached snapshot after disconnect.
        # Only the fresh reply can authorize committing the candidate.
        status = await self.request(offset=1)
        if status.data[:4] != version:
            raise ValueError("Diagnostic version changed")
        trial = program_info(status.data)
        if not trial.pending:
            if trial.digest != previous.digest:
                raise ValueError("Active version changed during recovery")
            raise ValueError(f"No pending candidate. {trial}")
        if (trial.digest != digest or status.receipt != start.receipt or status.next != start.next
                or status.state not in ("yielded", "halted") or status.value != expected):
            await self.request(ABORT)
            restored = await self.program()
            if restored.pending or restored.digest != previous.digest:
                raise ValueError("Could not verify rollback")
            raise ValueError(f"Startup check failed. Restored {restored.digest.hex()}")
        if version == TRIAL_VERSION:
            proof = await self.attest()
            if (program_info(proof.data) != trial or proof.state != status.state
                    or proof.value != expected or proof.pc != status.pc or proof.size != status.size):
                raise ValueError("Candidate changed during confirmation")
        committed = await self.request(CONFIRM, data=self._proof)
        active = await self.program()
        if (active != Program(False, "confirmed", digest) or self.state.receipt != committed.receipt
                or self.state.next != committed.next):
            raise ValueError("Could not verify committed program")
        return active

    async def write(self, offset, data):
        if not data or offset < 0 or offset + len(data) > 65536:
            raise ValueError("Invalid write range")
        block = UPLOAD if self.fast else 128
        for pos in range(0, len(data), block):
            await self.request(WRITE, offset + pos, data[pos : pos + block])
        return self.state

    async def read(self, offset, n):
        if not 0 < n <= 65536 - offset or offset < 0:
            raise ValueError("Invalid read range")
        buf = bytearray()
        while len(buf) < n:
            length = min(n - len(buf), 128)
            block = await self.request(READ, offset + len(buf), bytes([length]))
            if len(block.data) != length:
                raise ValueError("Wrong read length")
            buf.extend(block.data)
        return bytes(buf)


class Bluetooth:
    def __init__(self, address):
        self.address = address
        self.client = None
        self.can_stream = self.stream = False

    async def close(self):
        if self.client is not None:
            from bleak.exc import BleakError

            try:
                await self.client.disconnect()
            except BleakError as exc:
                raise ConnectionError("Bluetooth disconnect unconfirmed") from exc
            self.client = None

    async def reconnect(self):
        from bleak import BleakClient, BleakScanner
        from bleak.exc import BleakError

        try:
            await self.close()
            await self._connect(BleakClient, BleakScanner)
        except BleakError as exc:
            raise ConnectionError("Bluetooth connection failed") from exc

    async def _connect(self, client, scanner):
        if self.address is None:
            devices = await scanner.discover(timeout=5, service_uuids=[SERVICE])
            if len(devices) != 1:
                raise ConnectionError(
                    f"Found {len(devices)} POSITRON radios. Select one with --address"
                )
            self.address = devices[0].address
        self.client = client(self.address, timeout=15)
        await self.client.connect()
        char = self.client.services.get_characteristic(CHARACTERISTIC)
        self.can_stream = bool(char and "write-without-response" in char.properties)

    async def transfer(self, packet):
        from bleak.exc import BleakError

        try:
            return await self._exchange(packet)
        except (BleakError, OSError, EOFError) as exc:
            # Operator retries the identical signed packet after reconnect.
            # Keep the negotiated block size, acknowledge every fragment.
            self.stream = False
            raise ConnectionError("GATT transfer failed") from exc

    async def _exchange(self, packet):
        stream = self.stream and self.can_stream
        async with asyncio.timeout(12):
            for part in fragments(packet):
                ack = not stream or bool(part[0] & 128)
                await self.client.write_gatt_char(CHARACTERISTIC, part, response=ack)
            reply = bytes(await self.client.read_gatt_char(CHARACTERISTIC, use_cached=False))
            if packet == CHALLENGE and len(reply) == 25:
                return reply
            if len(reply) < 48 and (reply or stream):
                raise ConnectionError("Incomplete Bluetooth reply")
            return reply


async def command(op, line):
    match shlex.split(line):
        case ["status"]:
            return await op.request()
        case ["load", path]:
            return await op.install(assemble(Path(path).read_text()))
        case ["version"]:
            return await op.program()
        case ["replace", path, expected]:
            return await op.replace(assemble(Path(path).read_text()), int(expected, 0))
        case ["write", addr, data]:
            return await op.write(int(addr, 0), bytes.fromhex(data))
        case ["read", addr, n]:
            return (await op.read(int(addr, 0), int(n, 0))).hex()
        case ["run"]:
            return await op.request(RUN)
        case ["restart"]:
            return await op.request(RESTART)
        case _:
            raise ValueError(
                "Use status, version, replace FILE EXPECTED_R0, load FILE, write ADDR HEX, "
                "read ADDR SIZE, run, restart or quit"
            )


@contextmanager
def key_session(path, *, exclusive=True):
    """Keep a cooperative local writer lock on the open session file."""
    if os.name != "posix":
        raise ValueError("Use the private prompt on this operating system")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise ValueError("Expected your own private mode 0600 key file")
        if exclusive:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        key = stream.read(17)
        if len(key) != 16:
            raise ValueError("Expected a 16-byte key file")
        yield key


def private_key(path):
    """Read a private operator key on Linux."""
    with key_session(path, exclusive=False) as key:
        return key


def audio_path():
    config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config) / "positron/audio.key"


def challenge_key(root, payload):
    """The same 16-byte challenge and four-byte check travel by BLE or sound."""
    if len(root) == 16 and len(payload) == 20:
        nonce = payload[:16]
        if hmac.compare_digest(payload[16:], tag(root, CHALLENGE + nonce)[:4]):
            return tag(root, b"POS1\x01" + nonce)
    return None


async def provisioned_operator(link, root):
    """Only a fresh signed status can confirm the boot key and the receiver."""
    reply = await link.transfer(CHALLENGE)
    if not reply.startswith(CHALLENGE):
        raise ValueError("No provisioning challenge. Use F2 recovery or check the receiver")
    key = challenge_key(root, reply[len(CHALLENGE):])
    if key is None:
        raise ValueError("Provisioning check failed")
    op = Operator(link, key)
    await op.request()
    return op


def ultrasonic_packets(spectrum, bins, sync):
    """Combine overlapping observations of each 40 ms note in a noisy room."""
    import numpy as np

    # Include the neighbors of the nearest FFT bin for off-center carriers.
    power = np.abs(spectrum[:, bins[:, None] + np.arange(-1, 2)]) ** 2
    energy = np.lib.stride_tricks.sliding_window_view(power.sum(axis=2), 5, axis=0).sum(axis=2)
    # A laptop can attenuate the four pitches quite differently. Estimate
    # the relative gain per candidate frame, independent of its payload.
    trials = []
    for step in (8, 7.95, 8.05, 7.9, 8.1, 7.85, 8.15):
        offsets = np.rint(np.arange(96) * step).astype(int)
        starts = np.arange(len(energy) - offsets[-1])
        header = energy[starts[:, None] + offsets[:16]]
        gain = np.maximum(header.max(axis=1, keepdims=True), 1)
        hits = ((header / gain).argmax(axis=2) == sync).sum(axis=1)
        for start in starts[hits >= 12]:
            levels = energy[start + offsets]
            levels /= np.maximum(np.percentile(levels, 90, axis=0), 1)
            levels /= np.maximum(levels.sum(axis=1, keepdims=True), 1e-12)
            quality = levels[:16][np.arange(16), sync].mean() + levels[16:].max(axis=1).mean()
            trials.append((quality, levels[16:]))
    for _, levels in sorted(trials, key=lambda pair: -pair[0])[:4]:
        choices = levels.argsort(axis=1)
        data = choices[:, -1]
        yield data
        # A brief dropout can hide a note completely. Consider alternatives
        # only at the six least decisive positions. The frame check and BLE
        # authentication remain mandatory for every recovered challenge.
        ordered = np.sort(levels, axis=1)
        weak = np.argsort(ordered[:, -1] - ordered[:, -2])[:6]
        for j, i in enumerate(weak):
            for alt in choices[i, -2::-1]:
                adjusted = data.copy()
                adjusted[i] = alt
                yield adjusted
            for k in weak[:j]:
                adjusted = data.copy()
                adjusted[[i, k]] = choices[[i, k], -2]
                yield adjusted


def decode_tones(pcm, root, *, ultrasonic=False):
    """Decode mono s16le at 48 kHz for F3 or 16 kHz for the audible fallback."""
    import numpy as np

    # Sample eight times per note. Each analysis window spans half a note.
    if ultrasonic:
        rate, width, hop = 48000, 960, 240
        bins = np.rint(1193182 / np.arange(59, 55, -1) / 50).astype(int)
        sync = [0, 0, 3, 3, 1, 0, 2, 3, 0, 1, 3, 2, 1, 2, 2, 1]
        weights = [64, 16, 4, 1]
    else:
        rate, width, hop = 16000, 640, 160
        bins = np.arange(40, 101, 4)
        sync = [0, 15, 4, 11, 1, 14, 6, 9]
        weights = [16, 1]
    if len(pcm) < rate * 7.5:
        return None
    samples = np.frombuffer(pcm[-12 * rate:], dtype="<i2")
    windows = np.lib.stride_tricks.sliding_window_view(samples, width)[::hop]
    spectrum = np.fft.rfft(windows * np.hanning(width))
    notes = np.abs(spectrum[:, bins]).argmax(axis=1)

    def checked(data):
        packet = bytes((data.reshape(20, -1) @ weights).astype("u1"))
        return challenge_key(root, packet)

    # Try all alignments, allowing small differences in playback rate.
    for step in (8, 7.95, 8.05, 7.9, 8.1, 7.85, 8.15):
        offsets = np.rint(np.arange(24 * len(weights)) * step).astype(int)
        starts = np.arange(len(notes) - offsets[-1])
        header = notes[starts[:, None] + offsets[:len(sync)]]
        matches = (header == sync).sum(axis=1)
        for start in starts[matches >= len(sync) * 3 // 4]:
            if key := checked(notes[start + offsets[len(sync):]]):
                return key
    if ultrasonic:
        for data in ultrasonic_packets(spectrum, bins, sync):
            if key := checked(data):
                return key
    return None


def decode_audio(pcm, root):
    """Listen for either mode. Average triples for the original 16 kHz decoder."""
    import numpy as np

    key = decode_tones(pcm, root, ultrasonic=True)
    if key or len(pcm) < 360000:
        return key
    samples = np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 6 * 3)
    down = samples.reshape(-1, 3).mean(axis=1).astype("<i2")
    return decode_tones(down.tobytes(), root)


def audio_key(path):
    """Listen locally for a limited time. Close the microphone before BLE."""
    import select
    import subprocess

    root = private_key(path)
    import numpy  # noqa: F401  Check availability before opening the microphone.

    command = ["pw-record", "--raw", "--rate", "48000", "--channels", "1", "--format", "s16", "-"]
    pcm = bytearray()
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0) as mic:
        try:
            print("Listening for 30 seconds. Wait for AUTO or press F3. F4 is audible. Ctrl-C cancels.", flush=True)
            end = time.monotonic() + 30
            pending = 0
            while time.monotonic() < end:
                if not select.select([mic.stdout], [], [], 0.25)[0]:
                    continue
                chunk = mic.stdout.read(8192)
                if not chunk:
                    raise OSError("Microphone unavailable. Check the PipeWire input.")
                pcm.extend(chunk)
                del pcm[:-576000]
                pending += len(chunk)
                if pending >= 19200:
                    pending = 0
                    key = decode_audio(pcm[:len(pcm) & ~1], root)
                    if key:
                        return key
            raise TimeoutError("No matching tones. Retry closer, use the camera or type the key.")
        finally:
            mic.terminate()
            try:
                mic.wait(timeout=2)
            except subprocess.TimeoutExpired:
                mic.kill()


def frame_key(frame):
    """Accept one QR containing exactly the 32 printed hex digits."""
    import zxingcpp

    codes = zxingcpp.read_barcodes(frame, formats=zxingcpp.BarcodeFormat.QRCode)
    if len(codes) == 1 and re.fullmatch(rb"[0-9A-F]{32}", codes[0].bytes):
        return bytes.fromhex(codes[0].bytes.decode("ascii"))
    return None


def camera_key(index):
    """Read locally, without saving a camera frame or opening a URL."""
    import cv2

    if index < 0:
        raise ValueError("Choose a nonnegative camera index")
    title = "POSITRON - Show the boot QR - Esc cancels"
    camera = cv2.VideoCapture(index)
    window = False
    try:
        if not camera.isOpened():
            raise OSError("Camera unavailable. Check the index or use the typed key.")
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        end = time.monotonic() + 60
        while time.monotonic() < end:
            ok, frame = camera.read()
            if not ok:
                raise OSError("Camera frame unavailable")
            scale = min(1, 960 / frame.shape[1], 540 / frame.shape[0])
            cv2.imshow(title, cv2.resize(frame, None, fx=scale, fy=scale))
            window = True
            if cv2.waitKey(10) == 27 or cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                raise KeyboardInterrupt
            key = frame_key(frame)
            if key is not None:
                return key
        raise TimeoutError("No boot QR found in 60 seconds. Move closer or type the key.")
    finally:
        camera.release()
        if window:
            cv2.destroyAllWindows()


async def main(args):
    link = Bluetooth(args.address)
    if args.provisioned:
        root = private_key(args.provisioned)
    elif args.key_file:
        key = private_key(args.key_file)
    elif args.audio:
        key = audio_key(args.audio)
    elif args.camera is not None:
        key = camera_key(args.camera)
    else:
        key = bytes.fromhex(getpass.getpass("Private boot key on target: "))
    if not args.provisioned and len(key) != 16:
        raise ValueError("Expected 32 hex digits")
    try:
        await link.reconnect()
        if args.provisioned:
            op = await provisioned_operator(link, root)
        else:
            op = Operator(link, key)
            await op.request()
        print(op.state)
        if args.save_key:
            if os.name != "posix":
                raise ValueError("Saving a key requires POSIX file permissions")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            with os.fdopen(os.open(args.save_key, flags, 0o600), "wb") as stream:
                stream.write(op.key)
        for line in args.command:
            print(await command(op, line))
        while not args.command:
            line = await asyncio.to_thread(input, "ble> ")
            if line.strip() == "quit":
                return
            try:
                print(await command(op, line))
            except (ValueError, FileNotFoundError) as exc:
                print(exc)
    finally:
        await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    access = parser.add_mutually_exclusive_group()
    access.add_argument(
        "--save-key", type=Path, help="store a verified key in a new private local file"
    )
    access.add_argument(
        "--key-file", type=Path, help="read a private key saved on the operator only"
    )
    parser.add_argument(
        "--camera", type=int, nargs="?", const=0, help="scan boot QR with camera N (default 0)"
    )
    parser.add_argument(
        "--provisioned", type=Path, nargs="?", const=audio_path(),
        help="use the shared provisioning key over Bluetooth without opening the microphone",
    )
    parser.add_argument(
        "--audio", type=Path, nargs="?", const=audio_path(),
        help="listen for F3 or F4 tones with PipeWire and a provisioned pairing key (Linux)",
    )
    parser.add_argument("--address", help="Bluetooth device address if several targets are present")
    parser.add_argument(
        "-c", "--command", action="append", default=[], help="run in order, then disconnect"
    )
    args = parser.parse_args()
    if sum(x is not None for x in (args.camera, args.key_file, args.audio, args.provisioned)) > 1:
        parser.error("Choose one of --provisioned, --audio, --camera and --key-file")
    try:
        asyncio.run(main(args))
    except (KeyboardInterrupt, EOFError):
        pass
    except ImportError as exc:
        parser.exit(1, f"{exc}. Use bleak for Bluetooth, numpy for audio, opencv-python and zxing-cpp for QR.\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
