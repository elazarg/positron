"""Exercise the isolated 9560 INIT sequencer with a simulated service channel."""

import argparse
import ctypes as ct
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from bench import wifi_probe
from tools import x86_radio

PAGE = 4096
BUS = 0xA00001000  # Synthetic 36-bit address, unrelated to the host allocation.
TRANSFER, STATUS_OR, STATUS_SET, WAIT_ALIVE, ALIVE, RF_KILL = range(1, 7)
BAD_BOARD, BAD_IMAGE, BAD_PAGE, TIMEOUT, IO_ERROR, BAD_EVENT, BAD_FRAME, FW_ERROR = range(-1, -9, -1)
TICK, COMPLETE, FAILURE, RX = range(4)
U32, U64 = ct.c_uint32, ct.c_uint64


class Init(ct.Structure):
    _fields_ = [
        ("image", ct.c_void_p), ("page", ct.c_void_p),
        ("bus", U64), ("since", U64), ("last", U64),
        ("source", U32 * 9), ("index", U32), ("offset", U32),
        ("state", ct.c_int), ("ticket", U32), ("writes", (U32 * 2) * 6),
    ]


def compile_driver(directory):
    lib = Path(directory) / "init.so"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-ffreestanding",
                    "-fno-builtin", "-fPIC", "-shared", "-o", lib,
                    Path(__file__).with_name("wifi_9560.c")], check=True)
    driver = ct.CDLL(str(lib))
    driver.wifi_begin.argtypes = [
        ct.POINTER(Init), ct.POINTER(U32), ct.c_char_p, U32, ct.c_void_p, U32, U64, U64]
    driver.wifi_step.argtypes = [ct.POINTER(Init), U32, U32, U64, ct.c_char_p, U32]
    return driver


def alive(status=0xcafe, flags=0):
    """Synthetic short command header followed by ALIVE v3."""
    return struct.pack("<IBBHHH64x", 72, 1, 0, 0x8000, status, flags)


class Model:
    def __init__(self, driver, image, pci, *, bus=BUS, capacity=PAGE):
        self.driver = driver
        self.image = image  # Keep both buffers alive while C holds their addresses.
        self.page = ct.create_string_buffer(b"X" * PAGE, PAGE)
        self.s = Init()
        driver.wifi_begin(self.s, (U32 * 3)(*pci), self.image, len(image),
                          self.page, capacity, bus, 0)

    def step(self, event=COMPLETE, *, ticket=None, ms=None, packet=b""):
        return self.driver.wifi_step(
            self.s, event, self.s.ticket if ticket is None else ticket,
            self.s.last + 1 if ms is None else ms, packet, len(packet))

    def transfer(self):
        """Decode proposed register writes and reassemble their payloads in RAM."""
        sections, masks, finish = [], [], []
        payload = bytearray()
        chunks = 0
        for _ in range(160):
            writes = [tuple(reg) for reg in self.s.writes]
            if self.s.state == TRANSFER:
                address = writes[1][1]
                size = writes[3][1] & 0x0fffffff
                if not 0 < size <= PAGE or writes != [
                    (0x1e20, 0), (0x19c8, address), (0x1948, 0x1000),
                    (0x194c, 0xa0000000 | size), (0x1e28, 0x101003), (0x1e20, 0x80100000)
                ]:
                    raise ValueError("Invalid service-channel transfer")
                if not payload:
                    start = address
                if address != start + len(payload) or any(self.page.raw[size:]):
                    raise ValueError("Discontinuous transfer or exposed page tail")
                chunks += 1
                payload.extend(self.page.raw[:size])
            elif self.s.state == STATUS_OR:
                if not payload or writes[0] != (0x1af0, (2 << len(sections)) - 1):
                    raise ValueError("Unexpected section completion")
                sections.append((start, bytes(payload)))
                payload.clear()
                masks.append(writes[0][1])
            elif self.s.state == STATUS_SET:
                finish.append(writes[0])
            elif self.s.state == WAIT_ALIVE:
                if payload or finish != [(0x1af0, 0xffff), (0x1af0, 0xffffffff)]:
                    raise ValueError("Incomplete CPU status sequence")
                return sections, chunks, masks
            else:
                raise ValueError(f"Driver stopped in state {self.s.state}")
            self.step()
        raise ValueError("Sequencer did not finish")


def expected(image):
    """Independent walk of the pinned file's INIT records, skipping all runtime TLVs."""
    pos = 88
    while pos < len(image):
        kind, length = struct.unpack_from("<II", image, pos)
        if kind == 20:
            yield struct.unpack_from("<I", image, pos + 8)[0], image[pos + 12:pos + 8 + length]
        pos += 8 + ((length + 3) & ~3)


def exercise(firmware):
    record = json.loads((wifi_probe.RESULTS / "x86-ble/surface.json").read_text())
    pci = [int(word, 16) for word in record["hardware"]["preflight"]["pci"][1]]
    name, digest = wifi_probe.PREDATOR
    image = x86_radio.checked_input(firmware, name, digest)
    with tempfile.TemporaryDirectory() as tmp:
        driver = compile_driver(tmp)
        model = Model(driver, image, pci)
        sections, chunks, masks = model.transfer()
        if sections != list(expected(image)):
            raise ValueError("Reassembled bytes or destinations differ from INIT records")
        if model.step(RX, packet=alive()) != ALIVE:
            raise ValueError("Missing simulated ALIVE")
        cuts = 0
        for cut in range(chunks + len(masks) + 2):
            model = Model(driver, image, pci)
            for _ in range(cut):
                model.step()
            if (model.step(TICK, ms=model.s.last + 5000) != TIMEOUT
                    or model.step() != TIMEOUT):
                raise ValueError("Late completion advanced a timed-out transfer")
            cuts += 1
        model = Model(driver, image, pci)
        model.transfer()
        if model.step(RX, ms=model.s.last + 2000, packet=alive()) != TIMEOUT:
            raise ValueError("Late ALIVE accepted")
    return dict(physical=False, device_access=False, firmware_loaded=False, radio_traffic=False,
                firmware=name, sha256=digest, init_sections=len(sections),
                section_sizes=[len(data) for _, data in sections],
                payload_bytes=sum(len(data) for _, data in sections),
                payload_sha256=sha256(b"".join(data for _, data in sections)).hexdigest(),
                page_bytes=PAGE, transfers=chunks, status_or_masks=masks,
                timed_out_operations=cuts, simulated_alive_version=3, late_alive_rejected=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware", type=Path, default=Path("/lib/firmware"))
    print(json.dumps(exercise(parser.parse_args().firmware), indent=2))
