"""Follow the portable pointer trial through a USB debug TTY or its display."""

import argparse
import json
import os
import select
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .replay import parse, replay
from .wire import CUES, FRAME, MAGIC, SOURCES, Frame, Trial, check, packets


@contextmanager
def serial(path):
    import termios
    import tty

    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        old = termios.tcgetattr(fd)
        tty.setraw(fd, termios.TCSANOW)
        try:
            yield fd
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, old)
            except termios.error:
                pass  # A removed serial device can no longer be restored.
    finally:
        os.close(fd)


def receive(fd, controller):
    readers = [fd]
    if controller:
        readers.append(sys.stdin)
    while True:
        ready, _, _ = select.select(readers, [], [], 2)
        if fd in ready:
            block = os.read(fd, 4096)
            if not block:
                break
            yield block
        if sys.stdin in ready:
            line = sys.stdin.readline()
            if not line or line.strip() == "quit":
                break
            controller(line.strip())


def capture(images):
    import zxingcpp

    for image in images:
        for code in zxingcpp.read_barcodes(
            image, formats=zxingcpp.BarcodeFormat.QRCode
        ):
            if code.bytes.startswith(MAGIC):
                try:
                    Frame.read(code.bytes)
                except ValueError:
                    continue
                yield code.bytes


def photos(paths):
    from PIL import Image, ImageOps

    for path in paths:
        with Image.open(path) as photo:
            yield ImageOps.exif_transpose(photo).convert("RGB")


def video(source):
    import cv2

    camera = cv2.VideoCapture(source)
    try:
        check(camera.isOpened(), "Video source unavailable")
        while True:
            ok, image = camera.read()
            if not ok:
                break
            yield cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    finally:
        camera.release()


def recorded(path):
    with path.open("rb") as f:
        while raw := f.read(FRAME):
            Frame.read(raw)
            yield raw


def describe(result):
    lines = [f"{result['source']}  {result['access']}"]
    if result["source"] == "discovery":
        lines.append(
            "Input sources  "
            + "  ".join(f"{name} {count}" for name, count in result["found"].items())
            + ("  (partial)" if result["partial"] else "")
        )
    status = result.get("reply")
    if status and status["operation"]:
        lines.append(
            f"{status['operation']}  {status['owner']}  EFI {status['efi']}  detail {status['detail']:08X}"
        )
    lines.append(
        "Firmware handles  "
        + "  ".join(
            f"{name} {count if count < 255 else '?'}"
            for name, count in result["services"].items()
        )
    )
    if result.get("awaiting"):
        lines.append(
            f"Waiting for {result['awaiting']}  {result['samples']} reports  last {result['last_report'] or 'none'}"
        )
    previous = 0
    for row in result.get("decisions", []):
        count = row["total"] - previous
        previous = row["total"]
        explanation = ""
        if "candidates" in row and row["cue"] in (
            "down",
            "right and back",
            "down and back",
        ):
            x, y = row["candidates"]
            explanation = f"   candidates X {x} Y {y}"
            if row["next"] in ("right and back", "down and back"):
                explanation += "   use local Enter"
        lines.append(
            f"{row['cue']:>8}   {count:>5} reports   {row['cause']:<12}  ->  {row['next']}{explanation}"
        )
    if result.get("reason") == "silent" and result.get("decisions"):
        last = result["decisions"][-1]
        lines.append(
            f"Through stop   {last['idle']} empty polls   {last['waiting']} not ready   "
            f"{last['still']} stationary   {last['errors']} errors"
        )
    if "verdict" in result:
        reason = "" if result["reason"] == "none" else f"  {result['reason']}"
        lines.append(
            f"{result['verdict']}{reason}  {result['samples']} reports  replay {result['replay']}"
        )
        if t := result.get("timing"):
            lines.append(
                f"Local rule in µs   mean {t['mean_feed_us']}   worst {t['max_feed_us']}   "
                f"slowest cue {t['max_advance_us']}   shortest delivery gap {t['min_delivery_us']}"
            )
        if result["verdict"] == "passed":
            for name, field in zip(("X", "Y", "button"), result["fields"], strict=True):
                bit, width, sign = field
                lines.append(f"{name:>8}   bit {bit}   width {width}   sign {sign:+d}")
    else:
        lines.append(result["replay"])
    return "\n".join(lines)


class Reader:
    def __init__(self, *, output=None, fd=None, details=False):
        self.trial = Trial()
        self.output = output
        self.fd = fd
        self.details = details
        self.printed = self.observed = None
        self.last = 0
        self.finished = False
        self.result = None

    def command(self, choice):
        f = self.trial.latest
        if not f:
            print("Waiting for the first frame.", file=sys.stderr)
            return
        try:
            cmd = f.command(choice)
            check(os.write(self.fd, cmd) == len(cmd), "Short control write")
            print(
                f"Requested {choice}. Waiting for a fresh observation.", file=sys.stderr
            )
        except ValueError as exc:
            print(exc, file=sys.stderr)

    def observe(self, raw):
        item = Frame.read(raw)
        last = self.trial.latest
        if last and item.session != last.session:
            if not self.finished and last.cue != 10:
                print("Previous trial ended without a complete trace.", file=sys.stderr)
            self.trial = Trial()
            self.finished = False
            self.result = None
        self.trial.accept(item)
        if self.finished:
            return
        if self.output:
            self.output.write(raw)
        state = self.trial.latest
        now = time.monotonic()
        key = (state.session, state.cue)
        if key != self.printed or now - self.last > 2:
            self.printed, self.last = key, now
            header = self.trial.pages.get(0)
            source = (
                SOURCES[header[0] & 63]
                if header and (header[0] & 63) < len(SOURCES)
                else "waiting for header"
            )
            print(
                f"{state.session:08X}  {source}  {CUES[state.cue]}  "
                f"{self.trial.received}/{state.size} bytes  {state.idle} empty polls",
                file=sys.stderr,
                flush=True,
            )
        version = key + (state.size,)
        if not state.done and self.trial.complete() and version != self.observed:
            self.observed = version
            now_seen = parse(self.trial.contents(), state.cue, final=False)
            if now_seen["access"] == "waiting for plug":
                print(
                    "  Waiting for one new USB mouse. Plug it in and keep it still.",
                    file=sys.stderr,
                    flush=True,
                )
            elif now_seen.get("reply"):
                answer = now_seen["reply"]
                rows = now_seen["decisions"]
                samples = now_seen["samples"]
                previous = rows[-1]["total"] if rows else 0
                print(
                    f"  {answer['operation']}  {answer['owner']}  EFI {answer['efi']}  "
                    f"{CUES[state.cue]} reports {samples - previous}  total {samples}",
                    file=sys.stderr,
                    flush=True,
                )
        if state.done and self.trial.complete():
            self.result = replay(self.trial, reports=self.details)
            print(
                json.dumps(self.result, indent=2)
                if self.details
                else describe(self.result),
                flush=True,
            )
            self.finished = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--frames", type=Path, help="read saved .frames")
    group.add_argument(
        "--pictures", type=Path, nargs="+", help="one or more photos of a trial"
    )
    group.add_argument("--video", type=Path, help="a local recording of the trace view")
    group.add_argument("--camera", type=int, help="read a local camera only on request")
    group.add_argument("--serial", type=Path, help="dedicated Linux ttyDBC device")
    parser.add_argument(
        "--save", type=Path, help="create a private frame recording here"
    )
    parser.add_argument(
        "--control",
        action="store_true",
        help="accept 1-4, next, reset and quit from stdin",
    )
    parser.add_argument(
        "--details", action="store_true", help="include raw pointer reports as JSON"
    )
    args = parser.parse_args()
    if args.control and not args.serial:
        parser.error("--control requires --serial")
    with ExitStack() as resources:
        fd = resources.enter_context(serial(args.serial)) if args.serial else None
        output = None
        if args.save:
            out = os.open(args.save, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            output = resources.enter_context(os.fdopen(out, "wb", buffering=0))
        reader = Reader(fd=fd, output=output, details=args.details)
        if args.serial:
            if args.control:
                print("Type 1-4, next, reset or quit, then Enter.", file=sys.stderr)
            frames = packets(receive(fd, reader.command if args.control else None))
        elif args.frames:
            frames = recorded(args.frames)
        elif args.pictures:
            frames = capture(photos(args.pictures))
        else:
            frames = capture(
                video(os.fspath(args.video) if args.video else args.camera)
            )
        for raw in frames:
            reader.observe(raw)
            if reader.finished and args.camera is not None:
                break
        if not reader.finished and reader.trial.complete():
            last = reader.trial.latest
            partial = parse(
                reader.trial.contents(), last.cue, reports=args.details, final=False
            )
            print(json.dumps(partial, indent=2) if args.details else describe(partial))
        elif not reader.finished:
            parser.error(
                "No complete trial. Keep the trace view visible through a full cycle."
            )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
