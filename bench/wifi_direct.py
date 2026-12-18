"""Temporary protected group on the ThinkPad's second channel.

Run with system Python in isolated mode. The existing station and its
supplicant are never reconfigured. The new group has no IP service.
"""

import json
import os
import re
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NET = Path("/sys/class/net")
STATION = "wlp0s20f3"
GROUP = "pos-direct"
IW = "/usr/sbin/iw"
NM = "/usr/bin/nmcli"
SUPPLICANT = "/usr/sbin/wpa_supplicant"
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


def serve(index, link, proc, log, record, hold, client=False, *, session=False):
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
            print(json.dumps({"ready_mhz": mhz}), flush=True)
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
            readable, _, _ = select.select([sys.stdin], [], [], 0.25)
            if readable and sys.stdin.readline().strip() in ("stop", ""):
                if client and not record.get("authorized"):
                    raise ValueError("Invitation closed without a client")
                return
        else:
            time.sleep(0.25)
    raise ValueError("Group process exited")


def main(hold, client=False, *, session=False, paired=False):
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
        ticket = sys.stdin.readline(75 if paired else 43) if paired or client else None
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
    if sys.argv[1:] not in ([], ["--hold"], ["--client"], ["--session"], ["--paired"]):
        raise SystemExit("Expected an optional --hold, --client, --session or --paired")

    def stop(*_):
        raise SystemExit("Interrupted")

    for sig in SIGNALS:
        signal.signal(sig, stop)
    try:
        main(
            "--hold" in sys.argv,
            "--client" in sys.argv,
            session="--session" in sys.argv or "--paired" in sys.argv,
            paired="--paired" in sys.argv,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Local command failed: {Path(exc.cmd[0]).name}") from None
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
