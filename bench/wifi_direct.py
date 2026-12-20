"""Temporary protected group on the ThinkPad's second channel.

Run with system Python in isolated mode. The existing station and its
supplicant are never reconfigured. The new group has no IP service.
"""

import hmac
import json
import os
import re
import secrets
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from hashlib import sha256
from pathlib import Path

NET = Path("/sys/class/net")
STATION = "wlp0s20f3"
GROUP = "pos-direct"
IW = "/usr/sbin/iw"
NM = "/usr/bin/nmcli"
SUPPLICANT = "/usr/sbin/wpa_supplicant"
LOCAL_TYPE = 0x88B5  # IEEE local experimental EtherType
SIGNALS = tuple(s for s in signal.Signals if s.name in ("SIGINT", "SIGTERM", "SIGHUP"))


def run(*args):
    return subprocess.run(
        args, check=True, capture_output=True, text=True, timeout=5
    ).stdout.strip()


def channel(info, role):
    if not re.search(rf"(?m)^\s*type {role}\s*$", info):
        return None
    value = re.search(r"(?m)^\s*channel \d+ \((\d+) MHz\)", info)
    return int(value[1]) if value else None


def read(name, field):
    return (NET / name / field).read_text().strip()


def uplink():
    if read(STATION, "operstate") != "up":
        return None
    if channel(run(IW, "dev", STATION, "info"), "managed") != 5180:
        return None
    return read(STATION, "ifindex"), read(STATION, "carrier_changes")


def allowed(info):
    line = re.search(r"(?m)^\s*\* 2412(?:\.0)? MHz \[1\](.*)$", info)
    return bool(line and re.fullmatch(r" \(\d+(?:\.\d+)? dBm\)", line[1]))


def preflight():
    link = uplink()
    if (
        not link
        or read(STATION, "device/vendor") != "0x8086"
        or read(STATION, "device/device") != "0x7e40"
    ):
        raise ValueError("Need the measured ThinkPad and channel 36 uplink")
    if (NET / STATION / "phy80211").resolve().name != "phy0":
        raise ValueError("Unexpected radio")
    if (NET / GROUP).exists() or re.search(
        r"(?m)^\s*type (AP|P2P-GO|P2P-client)\s*$", run(IW, "dev")
    ):
        raise ValueError("Existing group or AP")
    if not allowed(run(IW, "phy", "phy0", "info")):
        raise ValueError("Channel 1 unavailable")
    return link


def configuration(ticket=None, *, paired=False):
    # Mode 3 requests the kernel's P2P-GO role. No discovery device,
    # WPS enrolment, shared uplink or persistent network profile.
    if paired:
        if ticket is None or not re.fullmatch(r"[0-9a-f]{8} [0-9a-f]{64}\n", ticket):
            raise ValueError("Invalid paired group")
        suffix, psk = ticket.strip().split()
    elif ticket is None:
        suffix, psk = secrets.token_hex(4), secrets.token_hex(32)
    else:
        if not re.fullmatch(r"[0-9a-f]{8} [A-Za-z0-9_-]{32}\n", ticket):
            raise ValueError("Invalid client invitation")
        suffix, password = ticket.strip().split()
        psk = f'"{password}"'
    return (
        "ap_scan=2\np2p_disabled=1\nnetwork={\n"
        f'    ssid="DIRECT-{suffix}-POSITRON"\n'
        "    mode=3\n    frequency=2412\n    proto=RSN\n"
        "    key_mgmt=WPA-PSK\n    pairwise=CCMP\n    group=CCMP\n"
        f"    psk={psk}\n"
        "}\n"
    )


def ours(index):
    dev = NET / GROUP
    return (
        index is not None
        and dev.exists()
        and read(GROUP, "ifindex") == index
        and (dev / "phy80211").resolve() == (NET / STATION / "phy80211").resolve()
    )


def remove(index):
    if ours(index):
        run(IW, "dev", GROUP, "del")
    return not (NET / GROUP).exists()


def setup():
    # The standalone nl80211 driver recognizes a pre-created AP device
    # at startup. It switches that device to P2P-GO before setting 2412.
    address = "02:" + secrets.token_bytes(5).hex(":")
    run(IW, "dev", STATION, "interface", "add", GROUP, "type", "__ap", "addr", address)
    return read(GROUP, "ifindex")


def prepare(index, record):
    if not ours(index):
        raise ValueError("Lost new interface")
    devices = run(NM, "-t", "-f", "DEVICE", "device", "status").splitlines()
    if GROUP in devices:
        run(NM, "device", "set", GROUP, "managed", "no")
        if run(NM, "-g", "GENERAL.NM-MANAGED", "device", "show", GROUP) != "no":
            raise ValueError("Group interface is still managed")
    if not ours(index):
        raise ValueError("New interface changed")
    # The system supplicant may already have changed the new device
    # into a second station before NetworkManager let go of it.
    info = run(IW, "dev", GROUP, "info")
    record["was_station"] = bool(re.search(r"(?m)^\s*type managed$", info))
    run("/usr/sbin/ip", "link", "set", "dev", GROUP, "down")
    run(IW, "dev", GROUP, "set", "type", "__ap")
    if not ours(index) or not re.search(
        r"(?m)^\s*type AP$", run(IW, "dev", GROUP, "info")
    ):
        raise ValueError("Need standalone AP interface")
    run("/usr/sbin/ip", "link", "set", "dev", GROUP, "addrgenmode", "none")


def events(log):
    # Never return raw supplicant output, including configuration errors.
    raw = os.pread(log.fileno(), 65536, 0)
    return [
        token
        for token in (
            "AP-ENABLED",
            "AP-DISABLED",
            "Failed to start AP functionality",
            "Failed to set beacon parameters",
            "Could not configure driver mode",
            "Failed to initialize driver interface",
            "Failed to read or parse configuration",
            "Failed to set frequency",
            "Failed to set channel",
            "Could not set interface UP",
            "Failed to set interface up",
            "Setup AP operations for P2P",
            "Failed to set interface into",
            "Could not set channel",
            "Failed to configure AP",
            "Operation not supported",
            "Invalid argument",
            "Device or resource busy",
            "AP-STA-CONNECTED",
        )
        if token.encode() in raw
    ]


def authorized(info):
    # Count an authorized port only on this temporary, private group.
    return bool(re.search(r"(?m)^\s*authorized:\s+yes\s*$", info))


def port_counts(info):
    """Only count ports on our isolated, ephemeral group. No addresses."""
    return {
        state: len(re.findall(rf"(?m)^\s*{state}:\s+yes\s*$", info))
        for state in ("authenticated", "associated", "authorized")
    }


def station_authorized(station):
    """Check this specific station. Old authorized entries can linger."""
    dump = run(IW, "dev", GROUP, "station", "dump")
    for block in re.split(r"(?m)^Station ", dump)[1:]:
        if block.startswith(station.hex(":") + " "):
            return authorized(block)
    return False


class Transfer:
    def __init__(self, key, nonce):
        self.key = hmac.digest(key, b"POS1FILE" + nonce, "sha256")

    def tag(self, head, block=b""):
        if block:
            head += sha256(block).digest()
        return hmac.digest(self.key, head, "sha256")


class TestObject(Transfer):
    """A fresh 16 KiB test object. Neither side accepts a file name or user data."""

    def __init__(self, key, nonce, record):
        super().__init__(key, nonce)
        self.source = secrets.token_bytes(16384)
        self.digest = sha256(self.source).digest()
        self.copy = bytearray(len(self.source))
        self.mask = 0
        self.deadline = time.monotonic() + 1
        self.counts = {
            "requests": 0,
            "blocks_sent": 0,
            "blocks_received": 0,
            "receipts": 0,
            "verified": False,
        }
        record.setdefault("transfers", []).append(self.counts)

    def reply(self, packet):
        if time.monotonic() > self.deadline or self.counts["requests"] >= 27:
            return []
        if len(packet) == 1100 and packet[:8] == b"POS1BACK":
            part = int.from_bytes(packet[8:12], "little")
            block = packet[76:]
            if (
                part >= 16
                or packet[12:44] != self.digest
                or not hmac.compare_digest(packet[44:76], self.tag(packet[:44], block))
            ):
                return []
            self.counts["requests"] += 1
            start = part * 1024
            if self.source[start : start + 1024] == block and not self.mask & (
                1 << part
            ):
                self.copy[start : start + 1024] = block
                self.mask |= 1 << part
                self.counts["blocks_received"] += 1
            return []
        if (
            len(packet) != 72
            or packet[:8] not in (b"POS1NEXT", b"POS1POLL")
            or any(packet[10:40])
            or not hmac.compare_digest(packet[40:], self.tag(packet[:40]))
        ):
            return []
        self.counts["requests"] += 1
        if packet[:8] == b"POS1POLL":
            digest = bytes(32)
            if self.mask == 65535:
                digest = sha256(self.copy).digest()
                self.counts["verified"] = (
                    digest == self.digest and self.copy == self.source
                )
                if not self.counts["verified"]:
                    return []
            head = b"POS1DONE" + self.mask.to_bytes(4, "little") + digest
            self.counts["receipts"] += 1
            return [head + self.tag(head)]
        have = int.from_bytes(packet[8:10], "little")
        packets = []
        for part in range(16):
            if have & (1 << part):
                continue
            start = part * 1024
            block = self.source[start : start + 1024]
            head = b"POS1DATA" + part.to_bytes(4, "little") + self.digest
            packets.append(head + self.tag(head, block) + block)
            self.counts["blocks_sent"] += 1
            if len(packets) == 4:
                break
        return packets


BOOK_BYTES = 1 << 20
BOOK_LIMIT = 64


class Handbook(Transfer):
    """One read-only object. A 16-bit block mask covers one of 64 windows."""

    def __init__(self, key, nonce, record, image, *, drop_first=False, serial=1):
        super().__init__(key, nonce)
        if len(image) != BOOK_BYTES:
            raise ValueError("Expected a 1 MiB handbook")
        self.source = image
        self.digest = sha256(image).digest()
        self.nonce = nonce
        self.serial = serial
        self.drop = drop_first
        self.deadline = time.monotonic() + 30
        self.sent = set()
        self.counts = {
            "sha256": self.digest.hex(),
            "reads": 0,
            "blocks_sent": 0,
            "distinct_blocks": 0,
            "dropped": 0,
            "accepted": 0,
        }
        record.setdefault("handbooks", []).append(self.counts)

    def reply(self, packet):
        if time.monotonic() > self.deadline:
            return []
        if len(packet) == 112 and packet[:8] == b"POS1SAVE":
            return self.receipt(packet)
        if (
            len(packet) != 72
            or packet[:8] != b"POS1READ"
            or any(packet[12:40])
            or self.counts["reads"] >= 384
            or self.counts["accepted"]
            or self.counts["dropped"]
            or not hmac.compare_digest(packet[40:], self.tag(packet[:40]))
        ):
            return []
        have, window = struct.unpack_from("<HH", packet, 8)
        if window >= 64 or have == 65535:
            return []
        self.counts["reads"] += 1
        replies = []
        for part in range(16):
            if have & (1 << part):
                continue
            index = 16 * window + part
            block = self.source[1024 * index : 1024 * (index + 1)]
            head = b"POS1PAGE" + struct.pack("<HH", part, window) + self.digest
            replies.append(head + self.tag(head, block) + block)
            self.sent.add(index)
            if len(replies) == 4:
                break
        self.counts["blocks_sent"] += len(replies)
        self.counts["distinct_blocks"] = len(self.sent)
        return replies

    def receipt(self, packet):
        expected = (
            b"POS1SAVE"
            + self.nonce
            + self.digest
            + struct.pack("<II", BOOK_BYTES, self.serial)
        )
        if (
            len(self.sent) != 1024
            or packet[:80] != expected
            or not hmac.compare_digest(packet[80:], self.tag(expected))
        ):
            return []
        # The fault injection is after authentication but before delivery to
        # the owner. No application receipt or acknowledgement escapes.
        if self.drop:
            self.drop = False
            self.counts["dropped"] += 1
            return []
        digest = sha256(packet).digest()
        self.counts["accepted"] = 1
        self.counts["receipt_sha256"] = digest.hex()
        head = b"POS1SEEN" + struct.pack("<I", self.serial) + digest
        return [head + self.tag(head)]


LINKED_OBJECTS = 8
SERVICE_OBJECTS = 4096
FLOW_LIMITS = {
    b"POS1FLOW": LINKED_OBJECTS,
    b"POS1LIVE": SERVICE_OBJECTS,
    b"POS1OPEN": BOOK_LIMIT,
}


class Echo:
    """One request per station, or a bounded series of checked objects."""

    def __init__(
        self, ticket, record, port, *, handbook=None, library=None, drop_first=False
    ):
        suffix, key = ticket.strip().split()
        self.name = f"DIRECT-{suffix}-POSITRON".encode()
        self.key = bytes.fromhex(key)
        self.port = port
        self.handbook = handbook
        self.library = library
        self.drop_first = drop_first
        self.used = set()
        self.flow = None
        self.label = None
        self.nonces = set()
        self.until = 0
        self.transfer = self.station = None
        self.opening = None
        self.record = record
        self.counts = record["messages"] = {"received": 0, "verified": 0, "sent": 0}

    def bind(self, index):
        self.owner = bytes.fromhex(read(GROUP, "address").replace(":", ""))
        if len(self.owner) != 6 or self.owner[0] != 2 or not ours(index):
            raise ValueError("Unexpected group owner")
        # Protocol zero until bound. Linux supplies the link header on send.
        self.port.bind((GROUP, LOCAL_TYPE))
        if str(socket.if_nametoindex(GROUP)) != index:
            raise ValueError("Group interface changed")
        self.port.setblocking(False)

    def send(self, reply, station):
        if self.port.sendto(reply, (GROUP, LOCAL_TYPE, 0, 0, station)) != len(reply):
            raise ValueError("Incomplete reply")

    def answer_transfer(self, packet, station):
        """Advance only on a whole verified return or an accepted archive receipt."""
        for reply in self.transfer.reply(packet):
            self.send(reply, station)
            if reply.startswith(b"POS1DONE"):
                if self.flow and self.transfer.counts["verified"]:
                    self.flow["verified"] = len(self.nonces)
                print(json.dumps({"transfer": self.transfer.counts}), flush=True)
            elif reply.startswith(b"POS1SEEN"):
                if self.flow:
                    self.flow["verified"] = len(self.nonces)
                print(json.dumps({"handbook": self.transfer.counts}), flush=True)
        if self.opening and self.transfer.counts["reads"]:
            self.opening = None
        # An abandoned download must not consume the one requested drop.
        if self.drop_first and self.transfer.counts.get("dropped"):
            self.drop_first = False

    def send_reply(self, reply, station):
        self.counts["verified"] += 1
        self.send(reply, station)
        self.counts["sent"] += 1
        print(json.dumps({"messages": self.counts}), flush=True)

    def repeat_opening(self, packet, station, index):
        """Reply to the same verified opening without resetting the download."""
        original, reply, repeats = self.opening
        if (
            repeats < 2
            and time.monotonic() < min(self.until, self.transfer.deadline)
            and hmac.compare_digest(packet, original)
            and station_authorized(station)
            and ours(index)
        ):
            self.send_reply(reply, station)
            self.opening = original, reply, repeats + 1
            self.flow["replies_repeated"] = self.flow.get("replies_repeated", 0) + 1

    def answer(self, index):
        try:
            packet, peer = self.port.recvfrom(1101)
        except BlockingIOError:
            return
        if peer[:3] != (GROUP, LOCAL_TYPE, socket.PACKET_HOST):
            return
        station = peer[4]
        label = packet[:8]
        book = self.handbook is not None and label == b"POS1BOOK"
        opening = label == b"POS1OPEN"
        resident = label == b"POS1LIVE"
        limit = FLOW_LIMITS.get(label)
        continuing = self.transfer and station == self.station
        if continuing and not limit:
            self.answer_transfer(packet, station)
            return
        self.counts["received"] += 1
        nonce = packet[8:40]
        if opening != (self.library is not None):
            return
        if continuing and opening and self.opening:
            self.repeat_opening(packet, station, index)
            return
        if continuing:
            # Only the same authorized station may advance a completed flow.
            if (
                not self.flow
                or label != self.label
                or self.flow["verified"] != len(self.nonces)
                or len(self.nonces) >= limit
                or nonce in self.nonces
                or time.monotonic() >= self.until
            ):
                return
        elif station in self.used or len(self.used) >= 64:
            return
        if (
            len(packet) != 72
            or (not book and not limit and label not in (b"POS1PING", b"POS1TEST"))
            or len(station) != 6
            or station[0] != 2
            or station == self.owner
        ):
            return
        if opening:
            serial, volume = struct.unpack_from("<IB", nonce)
            expected_serial = len(self.nonces) + 1 if continuing else 1
            if serial != expected_serial or volume >= len(self.library):
                return
        context = b"POSITRON Wi-Fi check v1" + self.name + self.owner + station
        key = hmac.digest(self.key, context, "sha256")
        expected = hmac.digest(key, packet[:40], "sha256")
        if not hmac.compare_digest(expected, packet[40:]):
            return
        if not station_authorized(station) or not ours(index):
            return
        self.used.add(station)
        head = b"POS1PONG" + packet[8:40]
        reply = head + hmac.digest(key, head, "sha256")
        self.transfer = self.station = None
        if not continuing:
            self.flow = None
            self.nonces.clear()
            if limit:
                self.label = label
                self.until = time.monotonic() + (3600 if resident or opening else 3)
                self.flow = {"started": 0, "verified": 0}
                if resident:
                    self.flow["resident"] = True
                self.record.setdefault("libraries" if opening else "flows", []).append(
                    self.flow
                )
        if limit:
            self.nonces.add(nonce)
            self.flow["started"] = len(self.nonces)
        if book or opening:
            self.transfer = Handbook(
                key,
                nonce,
                self.record,
                self.library[volume] if opening else self.handbook,
                drop_first=self.drop_first,
                serial=serial if opening else 1,
            )
            if opening:
                self.transfer.counts.update(serial=serial, volume=volume)
                self.opening = packet, reply, 0
            self.station = station
        elif limit or label == b"POS1TEST":
            self.transfer = TestObject(key, nonce, self.record)
            self.station = station
        self.send_reply(reply, station)


def serve(
    index, link, proc, log, record, hold, client=False, *, session=False, echo=None
):
    start = time.monotonic()
    ready = None
    while proc.poll() is None:
        if not ours(index):
            raise ValueError("Group interface changed")
        if uplink() != link:
            record["uplink_continuous"] = False
            raise ValueError("Uplink changed")
        mhz = channel(run(IW, "dev", GROUP, "info"), "P2P-GO")
        now = time.monotonic()
        seen = events(log)
        if "AP-DISABLED" in seen:
            raise ValueError("Group disabled")
        if mhz != 2412 or "AP-ENABLED" not in seen:
            if ready is not None or now - start > 8:
                raise ValueError("Group not active on channel 1")
            time.sleep(0.1)
            continue
        if ready is None:
            ready = now
            status = {"ready_mhz": mhz}
            if echo:
                echo.bind(index)
                status["echo"] = True
            print(json.dumps(status), flush=True)
        record["samples"] += 1
        record["active_ms"] = round(1000 * (now - ready))
        if hold or session:
            ports = port_counts(run(IW, "dev", GROUP, "station", "dump"))
            changes = record.setdefault("ports", [])
            if not changes or changes[-1]["counts"] != ports:
                changes.append({"ms": record["active_ms"], "counts": ports})
                print(json.dumps(changes[-1]), flush=True)
        if (
            client
            and not record.get("authorized")
            and authorized(run(IW, "dev", GROUP, "station", "dump"))
        ):
            record["authorized"] = True
            record["join_ms"] = record["active_ms"]
        if client:
            if record.get("authorized") and now - ready >= 10:
                return
            if now - ready >= 120:
                raise ValueError("No client confirmed")
        elif not session and now - ready >= (600 if hold else 10):
            return
        if hold or client or session:
            readers = [sys.stdin, echo.port] if echo else [sys.stdin]
            # Service one small transfer between the usual health samples.
            timeout = 0.25
            while timeout > 0:
                readable, _, _ = select.select(readers, [], [], timeout)
                if sys.stdin in readable and sys.stdin.readline().strip() in (
                    "stop",
                    "",
                ):
                    if client and not record.get("authorized"):
                        raise ValueError("Invitation closed without a client")
                    return
                if not echo or echo.port not in readable:
                    break
                echo.answer(index)
                timeout = 0.25 - (time.monotonic() - now)
        else:
            time.sleep(0.25)
    raise ValueError("Group process exited")


def main(
    hold,
    client=False,
    *,
    session=False,
    paired=False,
    echo=False,
    handbook=False,
    library=False,
    drop_first=False,
):
    if os.geteuid() != 0:
        raise SystemExit(
            "Creating a temporary wireless interface requires administrator access"
        )
    os.umask(0o077)
    link = preflight()
    record = {"samples": 0, "active_ms": 0, "uplink_continuous": True, "clean": False}
    index = proc = None
    with tempfile.TemporaryDirectory(dir="/run", prefix="positron-direct-") as temp:
        config = Path(temp) / "group.conf"
        image = volumes = None
        if handbook or library:
            # The unprivileged controller selects public Git blobs. The
            # helper reads fixed-size buffers and never opens an input path.
            ticket = sys.stdin.buffer.readline(75).decode("ascii")
            images = tuple(
                sys.stdin.buffer.read(BOOK_BYTES) for _ in range(2 if library else 1)
            )
            if any(len(item) != BOOK_BYTES for item in images):
                raise ValueError("Incomplete handbook")
            if library:
                volumes = images
            else:
                (image,) = images
        else:
            ticket = (
                sys.stdin.readline(75 if paired else 43) if paired or client else None
            )
        config.write_text(configuration(ticket, paired=paired))
        with tempfile.TemporaryFile(dir=temp) as log:
            try:
                previous = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
                try:
                    index = setup()
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK, previous)
                prepare(index, record)
                proc = subprocess.Popen(
                    [SUPPLICANT, "-Dnl80211", "-i", GROUP, "-c", str(config)],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                )
                if echo:
                    with socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, 0) as port:
                        serve(
                            index,
                            link,
                            proc,
                            log,
                            record,
                            hold,
                            session=True,
                            echo=Echo(
                                ticket,
                                record,
                                port,
                                handbook=image,
                                library=volumes,
                                drop_first=drop_first,
                            ),
                        )
                else:
                    serve(index, link, proc, log, record, hold, client, session=session)
            finally:
                for sig in SIGNALS:
                    signal.signal(sig, signal.SIG_IGN)
                if proc is not None:
                    record["events"] = events(log)
                    proc.terminate()
                    try:
                        proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                record["clean"] = remove(index)
                record["uplink_after"] = uplink() == link
                print(json.dumps(record), flush=True)
    if not record["clean"] or not record["uplink_after"] or record["active_ms"] < 10000:
        raise ValueError("Group, cleanup or uplink unconfirmed")


if __name__ == "__main__":
    if sys.argv[1:] not in (
        [],
        ["--hold"],
        ["--client"],
        ["--session"],
        ["--paired"],
        ["--echo"],
        ["--handbook"],
        ["--handbook", "--drop-first"],
        ["--library"],
        ["--library", "--drop-first"],
    ):
        raise SystemExit(
            "Expected --hold, --client, --session, --paired, --echo, --handbook or --library [--drop-first]"
        )

    def stop(*_):
        raise SystemExit("Interrupted")

    for sig in SIGNALS:
        signal.signal(sig, stop)
    try:
        main(
            "--hold" in sys.argv,
            "--client" in sys.argv,
            session="--session" in sys.argv or "--paired" in sys.argv,
            paired=any(
                a in sys.argv for a in ("--paired", "--echo", "--handbook", "--library")
            ),
            echo=any(a in sys.argv for a in ("--echo", "--handbook", "--library")),
            handbook="--handbook" in sys.argv,
            library="--library" in sys.argv,
            drop_first="--drop-first" in sys.argv,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Local command failed: {Path(exc.cmd[0]).name}") from None
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
