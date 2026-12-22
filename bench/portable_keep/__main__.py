"""Rehearse one confirmation, a service outage and a lost reply inside QEMU."""

import argparse
import json
import select
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from bench.operator.note_folder import ObservedFolder
from bench.portable_boot.guest import WRITES, guest
from bench.portable_boot.observe import CYAN, DIM, WHITE, wait
from bench.portable_keep.binding import switched
from bench.portable_keep.build import VERSION, build
from bench.portable_keep.service import HELLO, Frame, Service
from tools import portable

WAITING = "Waiting for VM store    /    Edits in RAM"
VERIFIED = "Earlier revision verified  /  Current edits in RAM"
REJECTED = "Worker replaced    /    Stale proposal refused"
CHECKING = "Checking VM store    /    Edits in RAM"


def require(claim, message):
    if not claim:
        raise ValueError(message)


class Store:
    """One disposable, create-only revision. Record exactly what crossed the socket."""

    def __init__(self, work, folder):
        self.service = Service(folder)
        self.folder = folder
        self.path = folder.path / folder.filename(1)
        self.endpoint = str(work / "copy.sock")
        self.requests = []
        self.connections = 0
        self.connect()

    def connect(self):
        self.port = socket.socket(socket.AF_UNIX)
        self.port.settimeout(10)
        self.port.connect(self.endpoint)
        self.connections += 1

    def close(self):
        self.port.close()

    def packet(self, op, store=1, rev=0, data=b"", number=0):
        self.port.sendall(
            Frame(op, self.service.binding, rev, number, data, store).encode()
        )

    def offer(self):
        offer = self.folder.probe()
        require(offer.reopen and not offer.objection(4096), "No usable temporary store")
        self.packet(b"O", rev=offer.require_head())

    def expect(self, op, data=b"", number=0):
        frame = Frame.receive(self.port)
        require(
            frame == Frame(op, self.service.binding, number=number, data=data),
            f"Unexpected {op!r} request",
        )
        self.requests.append(
            {
                "op": frame.op.decode(),
                "store": frame.slot,
                "revision": frame.revision,
                "bytes": len(frame.data),
                "read": frame.number,
            }
        )
        if frame.op == b"W":
            self.folder.put(frame.revision, frame.data)

    def quiet(self, seconds):
        require(
            not select.select([self.port], [], [], max(0, seconds))[0],
            "Unexpected request",
        )


def console(vm, *lines, timeout=6):
    log = vm.work / "console.log"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log.exists():
            page = log.read_bytes().split(b"\x1b[2J")[-1]
            if all(line.encode() in page for line in lines):
                return
        time.sleep(0.05)
    raise ValueError(f"Missing console output {lines}")


def reopen(path):
    return subprocess.check_output(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())",
            path,
        ]
    )


def exercise(vm, store, image, accel, case, seconds, out):
    text = case == "text"
    path = store.path
    observed = []

    def visible(draft, status, hint="", worker=""):
        confirmed = (
            "CONFIRMED   sun\r\n"
            if status != "RAM only" and status != "VM store selected"
            else ""
        )
        if text:
            console(vm, f"\r\n{draft}\r\n", status, hint, worker, confirmed)
        else:
            wait(
                vm.capture,
                lambda s: (
                    s.note(draft + " ")
                    and (
                        not confirmed
                        or (
                            s.says(164, 57, "CONFIRMED", DIM)
                            and s.says(232, 57, "sun ", WHITE)
                        )
                    )
                    and s.says(16, s.h - 40, status, CYAN)
                    and (not hint or s.says(16, s.h - 21, hint, WHITE))
                    and (not worker or s.says(s.w - 292, s.h - 40, worker, DIM))
                ),
                status,
                timeout=6,
            )
        observed.append(status)

    if text:
        console(vm, "TEXT CONSOLE", VERSION.upper(), timeout=40)
    else:
        wait(vm.capture, lambda s: s.home(VERSION), "home", 40)
    require(Frame.receive(store.port) == HELLO, "No initial offer request")
    vm.press("esc", *"sun", "f3")
    visible("sun", "RAM only", "Waiting for an empty VM store.")
    store.offer()
    visible("sun", "RAM only", "F2  Select VM store")
    vm.press("f2")
    visible("sun", "VM store selected", "F3  Keep this revision")
    vm.press("f3")
    store.expect(b"Q")
    store.packet(b"O", store=0)
    started = time.monotonic()
    visible("sun", WAITING, "Next check   Same store, still empty")
    # Watch the live wire throughout the service outage, including the wrong offer.
    store.packet(b"O", store=2)
    vm.press(*"ri", "esc", "tab")
    if text:
        console(vm, "DEVICE LIST")
    else:
        wait(vm.capture, lambda s: s.says(16, 52, "Device list", size=2), "device list")
    vm.press("r", "esc", *"se", "f4")
    visible(
        "sunrise", WAITING, "Next check   Same store, still empty", "Worker replaced"
    )
    if case == "graphics" and accel == "kvm":
        vm.save(out / "waiting.png")
    store.quiet(seconds - (time.monotonic() - started))
    elapsed = int((time.monotonic() - started) * 1000)
    require(
        elapsed >= seconds * 1000 and not path.exists(), "Unexpected offline effect"
    )
    store.offer()
    if case == "graphics":
        store.folder.disconnect = store.close
    store.expect(b"W", b"sun")
    if case == "graphics":
        require(store.folder.cut, "Expected link loss before directory sync")
        store.connect()
    visible("sunrise", "Write unverified", "Next check   Read revision 1 from VM store")
    # Two controls use the same worker. One gets a receipt, the other must time out.
    worker = "Worker replaced"
    if case == "ack":
        store.packet(b"A", rev=1)
    elif case != "conflict":
        vm.press("f4")
        worker = REJECTED
    store.expect(b"R", number=1)
    visible("sunrise", CHECKING, worker=worker)
    data = reopen(path)
    require(data == b"sun", "Wrong independently reopened revision")
    number = 1
    if text or case == "ack":
        if text:
            store.packet(b"N", rev=1, number=1)
        else:
            store.close()
            vm.press("s")
            visible("sunrises", CHECKING)
        # With an acknowledgement alone the first read must time out as unknown.
        visible(
            "sunrise" if text else "sunrises",
            "Readback unavailable    /    Result unknown",
            "Next check   Read revision 1",
        )
        if case == "ack":
            if accel == "kvm":
                vm.save(out / "unknown.png")
            vm.press("backspace")
            visible("sunrise", "Readback unavailable    /    Result unknown")
            store.connect()
        store.quiet(0.25)
        store.offer()
        number = 2
        store.expect(b"R", number=number)
        visible("sunrise", CHECKING)
        store.packet(b"D", rev=1, data=b"old", number=1)
        store.quiet(0.3)
        visible("sunrise", CHECKING)
    store.packet(b"D", store=2, rev=1, data=data, number=number)
    store.quiet(0.2)
    store.packet(b"D", rev=2, data=data, number=number)
    store.quiet(0.2)
    visible("sunrise", CHECKING)
    readback = store.folder.read(1)
    require(readback == data, "Read differs from a fresh process")
    reply = b"sin" if case == "conflict" else readback
    store.packet(b"D", rev=1, data=reply, number=number)
    result = "Conflict    /    Draft in RAM" if case == "conflict" else VERIFIED
    visible("sunrise", result, worker=worker)
    if not text and accel == "kvm":
        name = {"graphics": "verified", "ack": "compact", "conflict": "conflict"}[case]
        vm.save(out / f"{name}.png")
    store.offer()
    vm.press("esc", "esc")
    visible("sunrise", result)
    store.quiet(0.35)
    require(reopen(path) == data, "Stored revision changed")
    require(
        store.folder.puts == [1] and store.folder.reads == [1],
        "Unexpected folder calls",
    )
    require(
        list(store.folder.path.iterdir()) == [path],
        "Unexpected file in temporary folder",
    )
    vm.no_writes(image)
    stats = vm.drive_stats()
    return {
        "accelerator": accel,
        "case": case,
        "offline_ms": elapsed,
        "draft": "sunrise",
        "edits_with_socket_closed": ["sunrises", "sunrise"] if case == "ack" else [],
        "requests": store.requests,
        "folder": store.folder.trace,
        "writes": sum(row["op"] == "W" for row in store.requests),
        "write_reply": case == "ack",
        "reads": sum(row["op"] == "R" for row in store.requests),
        "reopened": data.decode(),
        "returned": reply.decode(),
        "worker_replacements": 2 if worker == REJECTED else 1,
        "obsolete_refused": worker == REJECTED,
        "observed": observed,
        "disk_counters": {
            drive: {f: row[f] for f in WRITES} for drive, row in stats.items()
        },
    }


def run(image, accel, case, seconds, out):
    text = case == "text"
    board = "i440fx-uhci" if case == "ack" else "q35"
    keyboard = "usb" if text or case == "ack" else "i8042"
    size = (0, 0) if text else (1280, 720) if case == "ack" else (1024, 768)
    with (
        guest(
            image, accel, *size, keyboard=keyboard, board=board, copy_port=True
        ) as vm,
        closing(ObservedFolder(vm.work / "store", trace=[])) as folder,
        closing(Store(vm.work, folder)) as store,
    ):
        if case == "binding":
            return switched(vm, store, image, accel, out)
        result = exercise(vm, store, image, accel, case, seconds, out)
        result.update(board=board, keyboard=keyboard)
        print(accel, case, result["observed"][-1], flush=True)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--smoke", action="store_true", help="Short wiring check only")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    image, info = build()
    _, baseline = portable.bundle()
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [
            pool.submit(
                run,
                image,
                accel,
                case,
                0 if args.smoke or case in ("conflict", "ack") else 60,
                args.out,
            )
            for case in ("graphics", "text", "conflict", "ack")
            for accel in ("kvm", "tcg")
        ]
        bindings = [
            pool.submit(run, image, accel, "binding", 0, args.out)
            for accel in ("kvm", "tcg")
        ]
        rows = [job.result() for job in jobs]
        attachments = [job.result() for job in bindings]
    record = {
        "build": info,
        "portable": baseline,
        "runs": rows,
        "attachments": attachments,
        "smoke": args.smoke,
        "screens": {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in sorted(args.out.glob("*.png"))
        },
    }
    (args.out / "trial.json").write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    main()
