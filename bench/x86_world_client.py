"""The independent client of the hosted x86 world: a person's fingers and eyes, as a process.

It is test equipment. It has its own monitor connection to the virtual
machine (`client`), which no relay or worker uses. It presses keys on the
machine's keyboard and reads the machine's display, and writes both to a
private log with times. The verdict of every trial is computed from this
log. It never talks to the relay or the worker and neither can read its log.

The supervisor drives it with one command per line on standard input and
gets one JSON line back for each:

    press K      read the display, then press key K (0..9)
    settle S     wait up to S seconds until the last key is answered and no key is held
    show S       wait up to S seconds until the display shows a held key
    wait S       keep watching for S seconds
    screen       the newest reading
    quit         close the log

Log records, one JSON object per line, all with `t` from `time.monotonic()`:

    start    sampling period
    screen   session, next, value, last, state, entry and exit, written when any of them changes
    press    index and key, written before the key is sent
    blind    an interval `t`..`until` in which no reading succeeded
    end      counts and the longest interval between two readings

What it cannot see is listed in `COVERAGE` and repeated in the report.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import threading
import time

from harness.x86_console import Console, Unreadable

COVERAGE = (
    "It samples the display. A state shown for less than one sampling period can be missed; "
    "a skipped NEXT is detected and scored unknown.",
    "Two rejections in a row look like one. A key that is rejected while the display already says "
    "CODE REJECTED may never be seen in the entry. The client then records only that its key is gone.",
    "Latency is an upper bound: the time of the first reading that shows the result.",
    "The display never shows the text of a loaded program. A wrong program is seen only at the next boost.",
    "It cannot tell who pressed a key. It knows only which keys it pressed itself.",
    "It reads the screen with the same glyph decoder as the relay, so a decoder fault is common to both.",
    "It shares a host and a clock with everything it measures.",
)


class Client:
    QUIET = .5      # seconds of CODE REJECTED and an empty entry after a press that mean the key is gone

    def __init__(self, directory, log, period=.05, console=None):
        self.console = console or Console(directory, "client")
        self.period = period
        self.quiet_since = None     # first of an unbroken run of readings: rejected, entry empty
        self.waiting = None         # index of the last press whose fate has not been seen
        self.lock = threading.Lock()          # one monitor connection, two threads
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.log = os.fdopen(fd, "w")
        self.latest = None
        self.presses = 0
        self.mark = (None, 0)
        self.rejections = 0
        self.samples = self.unreadable = 0
        self.max_gap = 0.0
        self.last_good = None
        self.failed_since = 0
        self.done = threading.Event()
        self.error = None
        self.write(type="start", t=time.monotonic(), wall=time.time(), period=period, pid=os.getpid())
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def write(self, **record):
        self.log.write(json.dumps(record, separators=(",", ":")) + "\n")
        self.log.flush()

    def sample(self):
        """One reading. Call with the lock held."""
        try:
            screen = self.console.read()
        except Unreadable:
            self.unreadable += 1
            self.failed_since += 1
            return None
        now = time.monotonic()
        self.samples += 1
        if self.last_good is not None:
            gap = now - self.last_good
            self.max_gap = max(self.max_gap, gap)
            if gap > max(4 * self.period, .3):
                self.write(type="blind", t=self.last_good, until=now,
                           kind="unreadable" if self.failed_since else "gap", frames=self.failed_since)
        self.last_good, self.failed_since = now, 0
        shown = {name: screen[name] for name in ("session", "next", "value", "last", "state", "entry", "exit")}
        if shown["state"] == "rejected" and shown["entry"] == "":
            self.quiet_since = self.quiet_since or now
            if self.waiting is not None and now - self.quiet_since >= self.QUIET:
                # Nothing on the display changed since the press, or it changed and changed back
                # between two readings. Either way the key is not held and nothing was applied.
                self.write(type="quiet", t=now, index=self.waiting, **{"from": self.quiet_since})
                self.waiting = None
                self.rejections += 1
        else:
            self.quiet_since = None
        if shown != self.latest:
            before = self.latest
            if before and shown["next"] != before["next"]:
                self.waiting = None
            if (before and shown["state"] == "rejected" and shown["entry"] == "" and shown["next"] == before["next"]
                    and (before["state"] != "rejected" or before["entry"] != "")):
                self.rejections += 1
                self.waiting = None
            self.latest = shown
            self.write(type="screen", t=now, **shown)
        return shown

    def watch(self):
        try:
            while not self.done.is_set():
                with self.lock:
                    self.sample()
                time.sleep(self.period)
        except Exception as exc:           # the machine went away: say so and stop sampling
            self.error = f"{type(exc).__name__}: {exc}"

    def press(self, key):
        if len(key) != 1 or key not in "0123456789":
            raise ValueError("Press one key of the number row")
        with self.lock:
            self.sample()
            self.mark = (self.latest["next"] if self.latest else None, self.rejections)
            index, self.presses = self.presses, self.presses + 1
            now = time.monotonic()
            self.write(type="press", t=now, index=index, key=key)
            self.console.press([key])
            if not (self.latest and self.latest["entry"]):
                self.waiting = index        # pressed into an empty entry: this key's fate is owed
            self.quiet_since = None         # only readings taken after the press count
        return dict(pressed=index, key=key, t=now)

    def until(self, done, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.error:
            if self.latest and done(self.latest):
                return True
            time.sleep(self.period / 2)
        return bool(self.latest and done(self.latest))

    def settle(self, seconds):
        was, rejected = self.mark
        ok = self.until(lambda s: s["entry"] == "" and (s["next"] != was or self.rejections > rejected or s["exit"]),
                        seconds)
        return dict(settled=ok, screen=self.latest)

    def close(self):
        self.done.set()
        self.thread.join(2)
        self.write(type="end", t=time.monotonic(), samples=self.samples, unreadable=self.unreadable,
                   max_gap=round(self.max_gap, 4), presses=self.presses, error=self.error)
        self.log.close()
        self.console.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("directory", type=Path, help="machine directory made by harness.x86_host start")
    parser.add_argument("--log", type=Path, required=True, help="new private file for this client's records")
    parser.add_argument("--period", type=float, default=.05, help="seconds between readings of the display")
    args = parser.parse_args(argv)
    client = Client(args.directory, args.log, args.period)
    try:
        print(json.dumps(dict(ready=True, pid=os.getpid())), flush=True)
        for line in sys.stdin:
            words = line.split()
            if not words:
                continue
            verb, argument = words[0], (words[1] if len(words) > 1 else None)
            if verb == "quit":
                break
            if verb == "press":
                reply = client.press(argument)
            elif verb == "settle":
                reply = client.settle(float(argument))
            elif verb == "show":
                reply = dict(shown=client.until(lambda s: s["entry"] != "", float(argument)), screen=client.latest)
            elif verb == "wait":
                time.sleep(float(argument))
                reply = dict(waited=float(argument))
            elif verb == "screen":
                reply = dict(screen=client.latest)
            else:
                reply = dict(error=f"unknown command {verb}")
            reply["error"] = reply.get("error") or client.error
            print(json.dumps(reply), flush=True)
    finally:
        client.close()
        print(json.dumps(dict(closed=True, error=client.error)), flush=True)


if __name__ == "__main__":
    main()
