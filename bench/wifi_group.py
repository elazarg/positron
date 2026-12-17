"""Brief, local-only autonomous group test on the measured ThinkPad."""

import json
import re
import signal
import subprocess
import time
from pathlib import Path

STATION = "wlp0s20f3"
NET = Path("/sys/class/net")
IW = "/usr/sbin/iw"


def run(*args):
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=5
    ).stdout


def groups(raw):
    found = {}
    for item in re.split(
        r"(?m)^[ \t]*(?:Interface |Unnamed/non-netdev interface)", raw
    )[1:]:
        if not item or item.startswith("\n"):
            continue
        name = item.splitlines()[0].strip()
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", name):
            raise ValueError("Unexpected interface")
        if re.search(r"(?m)^\s*type P2P-GO\s*$", item):
            freq = re.search(r"channel \d+ \((\d+) MHz\)", item)
            index = re.search(r"(?m)^\s*ifindex (\d+)$", item)
            if not index:
                raise ValueError("Missing interface index")
            found[name] = (int(index[1]), int(freq[1]) if freq else None)
    return found


def snapshot():
    return groups(run(IW, "dev"))


def connected():
    return (NET / STATION / "operstate").read_text().strip() == "up"


def cli(interface, *args):
    return run("/usr/sbin/wpa_cli", "-i", interface, *args).strip()


def owner(group, existing):
    if len(group) != 1:
        return None
    name, (index, _) = next(iter(group.items()))
    if name in existing or not re.fullmatch(
        r"p2p-" + re.escape(STATION) + r"-[0-9]+", name
    ):
        return None
    return name, index


def cleanup(control, created, existing):
    if not created:
        return False
    name, index = created
    for i in range(5):
        current = snapshot()
        if not current:
            return not (NET / name).exists()
        if owner(current, existing) != created:
            return False
        if i == 0:
            cli(control, "p2p_group_remove", name)
        elif i == 3 and current[name][1] is None:
            # A failed GO start can leave just a disconnected kernel device.
            dev = NET / name
            if (
                (dev / "operstate").read_text().strip() == "down"
                and int((dev / "ifindex").read_text()) == index
                and snapshot() == current
            ):
                run(IW, "dev", name, "del")
        time.sleep(0.5)
    return False


def main():
    if not connected() or snapshot():
        raise SystemExit("Need an active uplink and no existing group")
    controls = [
        i
        for i in ("p2p-dev-" + STATION, STATION)
        if Path("/run/wpa_supplicant", i).is_socket() and cli(i, "ping") == "PONG"
    ]
    if not controls:
        raise SystemExit("No control socket for measured station")
    record = {
        "group_requested": False,
        "group_mhz": None,
        "uplink_up": True,
        "clean": False,
    }
    existing = {d.name for d in NET.iterdir()}
    created = None
    record["active_samples"] = 0
    try:
        for control in controls:
            if cli(control, "p2p_group_add", "freq=2412") == "OK":
                record["group_requested"] = True
                break
        if not record["group_requested"]:
            raise SystemExit("Group request rejected")
        for _ in range(40):
            time.sleep(0.25)
            group = snapshot()
            record["uplink_up"] &= connected()
            if group:
                created = created or owner(group, existing)
                if not created or owner(group, existing) != created:
                    break
                record["group_mhz"] = group[created[0]][1]
                record["active_samples"] += record["group_mhz"] == 2412
            if not record["uplink_up"]:
                break
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        if record["group_requested"]:
            group = snapshot()
            created = created or owner(group, existing)
            record["clean"] = (
                cleanup(control, created, existing) if created else not group
            )
        record["uplink_after"] = connected()
        print(json.dumps(record, indent=2), flush=True)
    if not record["clean"]:
        raise SystemExit("Group cleanup unconfirmed")
    if (
        not record["uplink_up"]
        or not record["uplink_after"]
        or record["active_samples"] < 36
    ):
        raise SystemExit("Group or uplink did not stay up")


if __name__ == "__main__":

    def stop(*_):
        raise SystemExit("Interrupted")

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    main()
