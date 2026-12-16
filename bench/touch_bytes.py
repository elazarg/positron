"""Exercise the literal x86 routines extracted from the verified touch EFI."""

import json
from hashlib import sha256
from struct import pack

from unicorn import UC_ARCH_X86, UC_HOOK_MEM_WRITE, UC_MODE_64, Uc
from unicorn.x86_const import (
    UC_X86_REG_EAX,
    UC_X86_REG_R8,
    UC_X86_REG_R9,
    UC_X86_REG_RCX,
    UC_X86_REG_RDX,
    UC_X86_REG_RIP,
    UC_X86_REG_RSP,
)

from tools import build_x86, x86_media

CODE, BAR, CMD, OUT, STACK, END = (0x1000 * i for i in range(1, 7))


def extract():
    efi = x86_media._read_loader(build_x86.verified_image(touch=True))
    data = {}
    for line in (build_x86.SOURCE / "touch/ports.S").read_text().splitlines():
        if line.endswith(":") and not line.startswith("#"):
            name = line[:-1]
            data[name] = b""
        if line.strip().startswith(".byte"):
            data[name] += bytes(int(i, 0) for i in line.split(".byte")[1].split(","))
    blob = b"".join(data.values())
    assert efi.count(blob) == 1
    return data, sha256(blob).hexdigest()


def setup(blob, *args):
    cpu = Uc(UC_ARCH_X86, UC_MODE_64)
    cpu.mem_map(CODE, END)
    cpu.mem_write(CODE, blob)
    cpu.mem_write(STACK, pack("<Q", END))
    cpu.reg_write(UC_X86_REG_RSP, STACK)
    for reg, arg in zip(
        (UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_R9), args
    ):
        cpu.reg_write(reg, arg)
    return cpu


def run(cpu):
    cpu.emu_start(CODE, END, count=3000000)
    assert cpu.reg_read(UC_X86_REG_RIP) == END
    return cpu.reg_read(UC_X86_REG_EAX)


def transaction(blob, fault=None):
    commands = [1, 0, 0x500] + [0x100] * 28 + [0x300]
    cpu = setup(blob, BAR, CMD, len(commands), OUT)
    cpu.mem_write(CMD, pack("<33I", 0x15, *commands))
    writes = []

    def put(offset, value):
        cpu.mem_write(BAR + offset, pack("<I", value))

    def device(uc, kind, address, size, value, user):
        if address == BAR + 16:
            writes.append(value)
            if fault == "abort":
                put(0x34, 0x40)
                put(0x80, 1)
            elif value & 0x200:
                put(0x34, 0x200)

    # Echo the low byte of DATA_CMD. The final write must have STOP.
    cpu.hook_add(UC_HOOK_MEM_WRITE, device, begin=BAR, end=BAR + 255)
    put(0x70, 0 if fault == "tx" else 2 if fault == "rx" else 10)
    if fault == "disable":
        put(0x9C, 1)
    result = run(cpu)
    assert cpu.mem_read(BAR + 0x6C, 4) == bytes(4)
    if not fault:
        assert writes == commands and cpu.mem_read(BAR + 4, 4) == pack("<I", 0x15)
        assert cpu.mem_read(OUT, 30) == bytes(30)
        assert result == 0
    else:
        assert result == (0x40000001 if fault == "abort" else 0x80000000)
    return result


def main():
    data, digest = extract()
    for packet, ps2, x, y in [
        (b"\x18\xff\x80", 1, -1, -128),
        (b"\x28\xf0\xff", 1, 240, 1),
        (b"\x01\x80\x7f", 0, -128, 127),
    ]:
        cpu = setup(data["motion"], CMD, ps2)
        cpu.mem_write(CMD, packet)
        assert pack("<I", run(cpu)) == pack("<hh", x, y)
    results = {
        fault or "read": transaction(data["dw_transfer"], fault)
        for fault in (None, "abort", "disable", "tx", "rx")
    }
    print(
        json.dumps(
            {
                "sha256": digest,
                "bytes": sum(map(len, data.values())),
                "motion_cases": 3,
                "designware": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
