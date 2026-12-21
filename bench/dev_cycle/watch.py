"""Follow a one-use input trial onto the map without changing connections."""

import sys

from bench.input_lab.wire import CUES, Frame
from bench.input_radio.monitor import Observer

from . import protocol

CARDS = (
    "none",
    "Bluetooth",
    "Processor",
    "Pointer",
    "Keyboard",
    "Display",
    "Network",
    "USB",
    "Memory",
)
EXITS = {
    "refresh": "R or Refresh",
    "input_lost": "input lost",
    "display_failed": "display failed",
    "finish": "return requested",
}


def describe(receipt):
    stats = receipt.map
    if receipt.on_map:
        label = "Map open"
    elif stats and stats.exit != "none":
        label = f"Last map closed ({EXITS[stats.exit]})"
    elif not stats and receipt.last_card:
        label = "Last map"
    else:
        return None
    parts = [label, f"Last mouse click on a card   {CARDS[receipt.last_card]}"]
    if stats:
        parts += [
            f"Reports {stats.reports}",
            f"Frames {stats.frames}",
            f"Largest batch {stats.max_batch}",
        ]
    return "   ·   ".join(parts)


class MapObserver(Observer):
    """Keep observing after replay. A return or a cue is never retried."""

    def __init__(self, link, root, reconnects):
        super().__init__(link, root, reconnects)
        self.expected = None
        self.latest = None
        self.shown = None

    async def connect(self):
        if self.monitor is not None:
            return
        await super().connect()
        # The cue and input session can change on R. The signed image,
        # one-use role, slot and sequence must remain the same.
        receipt = await protocol.identify(self.monitor, self.expected)
        if self.expected is None:
            self.expected = {
                k: getattr(receipt, k)
                for k in ("sequence", "slot", "kind", "length", "sha256")
            }
        self.shown = None
        self.update(receipt)

    def update(self, receipt):
        self.latest = receipt
        line = describe(receipt)
        if line and line != self.shown:
            print(line, file=sys.stderr, flush=True)
        self.shown = line

    async def status(self):
        while True:
            try:
                if self.monitor is None:
                    await self.connect()
                else:
                    self.update(await protocol.identify(self.monitor, self.expected))
                return self.latest
            except (ConnectionError, TimeoutError, EOFError) as exc:
                self.lost(exc)

    async def read(self, trial=None):
        raw = await super().read(trial)
        if self.latest.on_map:
            # R can arrive while the viewer is still fetching a long trace.
            # A new session needs a fresh status before accepting controls.
            frame = Frame.read(raw)
            if (frame.session, frame.cue) != (self.latest.session, self.latest.cue):
                await self.status()
        return raw

    async def collect(self, reader):
        frame = reader.trial.latest
        if reader.finished and CUES[frame.cue] == "passed":
            receipt = await self.status()
            # A complete replay is immutable. While the same verdict is
            # showing, read the map instead of rereading the final page.
            if (receipt.session, receipt.cue) == (frame.session, frame.cue):
                return
        await super().collect(reader)

    async def command(self, frame, choice):
        if not self.latest.on_map and CUES[frame.cue] == "passed":
            # The operator might have pressed Enter since our last read.
            current = await self.status()
            if (current.session, current.cue) != (frame.session, frame.cue):
                print("Trial changed. Wait for the current cue.", file=sys.stderr)
                return False
        if self.latest.on_map:
            print(
                "Map open. Press R on the machine to return to the lab.",
                file=sys.stderr,
            )
            return False
        return await super().command(frame, choice)
