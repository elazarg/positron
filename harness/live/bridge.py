"""Drive a single authenticated terminal. No line data goes into telemetry."""

import asyncio
import time

from harness import ble_monitor as monitor, ble_monitor_screen as ui, x86_ble as ble
from harness.live.program import INPUT, READY, RESPONSE, terminal
from harness.live.shell import Workspace


def require(ok, message):
    if not ok:
        raise ValueError(message)


class Bridge:
    def __init__(self, op, progress=None):
        self.op = op
        self.progress = progress or (lambda stage: None)
        self.commands = 0
        self.local_meter = 0
        self.longest = 0
        self.last = 0
        self.poll_ms = 0
        self.install_bytes_per_s = None
        self.workspace = None

    async def install(self, previous=None, next_number=None, *, wide=False):
        state, health = await monitor.sample(self.op)
        require(health and health.get("trial_pending") is False, "Expected idle version 2 loader")
        require(not state.staged, "An upload is pending")
        if previous is None:
            require(state.state == "empty" and state.next == 1, "Expected a new boot")
        else:
            require(state.state == "halted" and state.next == next_number and
                    previous == health["program_sha256"], "Unexpected previous program")
        self.prepare(health, wide)
        self.progress("installing")
        started = time.monotonic()
        active = await self.op.replace(self.term.code, READY)
        require(active.digest == self.term.digest, "Unexpected terminal digest")
        self.progress("drawing")
        await self.op.write(ui.BASE, self.term.assets)
        for _ in range(32):
            state = await self.op.request(ble.RUN)
            if state.state == "waiting":
                break
            require(state.state == "yielded", "Drawing failed")
        require(state.state == "waiting" and state.pc == self.term.key_pc + 1, "No prompt")
        # Re-open the operator connection once before declaring readiness.
        await self.op.transport.reconnect()
        info = await self.op.program()
        require(not info.pending and info.digest == self.term.digest, "Program changed on reconnect")
        require(self.op.state.next == state.next and self.op.state.receipt == state.receipt,
                "Command changed during startup")
        size = len(self.term.code) + len(self.term.assets)
        self.install_bytes_per_s = round(size / (time.monotonic() - started), 1)
        self.progress("ready")

    def prepare(self, health, wide):
        usb, wifi = (row[0] for row in health["pci"])
        self.term = terminal(usb, wifi, wide=wide)
        info = f"USB {ui.rows(usb, wifi)[0][1]}\nBLE {health['bluetooth_usb']}\nWIFI {ui.rows(usb, wifi)[6][1]}"
        self.workspace = Workspace(info)

    async def resume(self, next_number, *, wide=False):
        """Adopt an existing key wait. No code, RAM or screen writes."""
        state, health = await monitor.sample(self.op)
        require(health and health.get("trial_pending") is False, "Expected version 2")
        self.prepare(health, wide)
        require(state.next == next_number and not state.staged
                and health["program_sha256"] == self.term.digest.hex()
                and state.state == "waiting" and state.pc == self.term.key_pc + 1,
                "Expected the known terminal waiting at the specified NEXT")
        self.progress("recovering")
        self.workspace.recover_rules(await self.op.read(36864, 32 * 64))
        # A submission can arrive during readback. step handles it normally.
        self.local_meter = state.value
        self.progress("ready")

    async def step(self):
        """One status poll. Local editing and installed rules need no RUN grants."""
        before = self.op.state
        started = time.monotonic()
        state = await self.op.request()
        self.poll_ms = round(1000 * (time.monotonic() - started))
        require(state.next == before.next and state.receipt == before.receipt, "Another operator took over")
        if state.state == "waiting":
            require(state.pc == self.term.key_pc + 1, "Unknown keyboard request")
            self.local_meter = state.value
            return "ready"
        if state.state == "yielded" and state.pc == self.term.key_pc:
            return "paused"
        require(state.state == "yielded" and state.pc == self.term.request_pc
                and 1 <= state.value <= 80, "Unexpected VM state")
        start = time.monotonic()
        # Read exactly the submitted bytes, leaving any editing and
        # recalled text in the target. Never read the loader's local pad.
        request = await self.op.read(INPUT, state.value)
        reply = self.workspace.answer(request.decode("ascii"))
        packet = reply.packet(wide=self.term.wide)
        if not self.op.fast:
            await self.op.write(RESPONSE, packet)
        # A full display clear or final wipe can exceed one slice. Continue
        # only the current response, never grant through another request.
        for i in range(32):
            if i == 0 and self.op.fast:
                result = await self.op.request(ble.WRITE_RUN, RESPONSE, packet)
            else:
                result = await self.op.request(ble.RUN)
            if (not self.term.wide or result.state != "yielded" or
                    result.pc in (self.term.request_pc, self.term.key_pc)):
                break
        self.commands += 1
        self.last = round(1000 * (time.monotonic() - start))
        self.longest = max(self.longest, self.last)
        if reply.slot == 255:
            require(result.state == "halted", "Unexpected shutdown state")
            return "closed"
        require(result.state == "waiting" and result.pc == self.term.key_pc + 1, "Lost prompt")
        return "answered"

    async def serve(self):
        last_update = 0
        while True:
            phase = await self.step()
            if phase in ("closed", "paused"):
                self.progress(phase)
                return
            # Publish completed polls for the observer. Never add radio traffic
            # or refresh a stale file while a request is blocked.
            if phase == "answered" or time.monotonic() - last_update >= 0.25:
                self.progress("ready")
                last_update = time.monotonic()
            await asyncio.sleep(0.02 if self.op.fast else 0.15)
