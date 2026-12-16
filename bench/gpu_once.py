"""One fixed native Intel GPU batch. Observe its effect after losing the x86 submitter."""

import argparse
import ctypes as C
import errno
import fcntl
import json
import mmap
import os
from pathlib import Path
import platform
import resource
import signal
import stat
import struct
import time

# No compiler or assembler. GPU virtual addresses inside a new i915 context.
# MI_STORE_DWORD_IMM [0x00200800], "POSI", MI_BATCH_BUFFER_END, MI_NOOP
GPU = bytes.fromhex("02 00 00 10  00 08 20 00  00 00 00 00  50 4f 53 49  00 00 00 05  00 00 00 00")
# Linux x86-64: mov eax,16 (ioctl) / syscall / test eax,eax / jnz ret / ud2 / ret
CPU = bytes.fromhex("b8 10 00 00 00  0f 05  85 c0  75 02  0f 0b  c3")
PAGE = 4096
ZERO = bytes(PAGE)
CYAN = bytes.fromhex("eb dd 61 ff")
# Linux x86-64 DRM_IOCTL_I915_GEM_* numbers, include/uapi/drm/i915_drm.h
CREATE, OFFSET, EXEC, WAIT = 0xc010645b, 0xc0206464, 0x40406469, 0xc010646c
NODE = Path("/dev/dri/renderD128")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def host():
    check(platform.system() == "Linux" and platform.machine() == "x86_64"
          and C.sizeof(C.c_void_p) == 8 and mmap.PAGESIZE == PAGE,
          "Requires x86-64 Linux with 4 KiB pages")


def device(fd):
    st = os.fstat(fd)
    sys = Path("/sys/class/drm") / NODE.name
    check(stat.S_ISCHR(st.st_mode)
          and (sys / "dev").read_text().strip() == f"{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}",
          "Unexpected render node")
    gpu = sys / "device"
    check((gpu / "driver").resolve().name == "i915"
          and (gpu / "vendor").read_text().strip() == "0x8086"
          and (gpu / "device").read_text().strip() == "0x7d45", "Unverified GPU")


def buffer(fd, writable):
    size, handle, _ = struct.unpack("<QII", fcntl.ioctl(fd, CREATE, struct.pack("<QII", PAGE, 0, 0)))
    check(size == PAGE and handle, "Unexpected GEM allocation")
    result = fcntl.ioctl(fd, OFFSET, struct.pack("<IIQQQ", handle, 0, 0, 1, 0))  # WC
    offset = struct.unpack_from("<Q", result, 8)[0]
    prot = mmap.PROT_READ | (mmap.PROT_WRITE if writable else 0)
    return handle, mmap.mmap(fd, PAGE, flags=mmap.MAP_SHARED, prot=prot, offset=offset)


def submit(fd, target, batch, before):
    """Only called in the disposable process. A rejected ioctl returns its errno."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    libc = C.CDLL(None)
    check(libc.prctl(4, 0, 0, 0, 0) == 0, "Cannot disable core dumps")  # PR_SET_DUMPABLE
    signal.signal(signal.SIGILL, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGILL])
    # PINNED | SUPPORTS_48B_ADDRESS, WRITE only on the destination.
    objects = C.create_string_buffer(
        struct.pack("<II6Q", target, 0, 0, 0, 0x200000, 0x1c, 0, 0)
        + struct.pack("<II6Q", batch, 0, 0, 0, 0x400000, 0x18, 0, 0))
    request = struct.pack("<Q6I4Q", C.addressof(objects), 2, 0, len(GPU), 0, 0, 0,
                          0, 0x803, 0, 0)  # NO_RELOC | BLT
    with mmap.mmap(-1, PAGE, flags=mmap.MAP_PRIVATE, prot=mmap.PROT_READ | mmap.PROT_WRITE) as code:
        code[:len(CPU)] = CPU
        base = C.addressof(C.c_char.from_buffer(code))
        check(libc.mprotect(C.c_void_p(base), PAGE, mmap.PROT_READ | mmap.PROT_EXEC) == 0,
              "Cannot seal native probe RX")
        call = C.CFUNCTYPE(C.c_int, C.c_int, C.c_ulong, C.c_char_p)
        return call(base + (11 if before else 0))(fd, EXEC, request)


def worker(fd, target, batch, before):
    pid = os.fork()
    if not pid:
        try:
            result = submit(fd, target, batch, before)
            os._exit(-result if -125 <= result < 0 else 126)
        except BaseException:
            os._exit(127)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return os.waitstatus_to_exitcode(status)
        time.sleep(.001)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    raise TimeoutError("Submitter stalled")


def disposition(page, pixel=b"POSI"):
    if page == ZERO:
        return "unchanged"
    if page == bytes(2048) + pixel + bytes(2044):
        return "applied"
    return "unknown"


def observe(fd, target, page, pixel):
    # A new process receives no cut position or return value from the submitter.
    pid = os.fork()
    if not pid:
        try:
            fcntl.ioctl(fd, WAIT, struct.pack("<IIq", target, 0, 2_000_000_000))
            os._exit({"unchanged": 0, "applied": 1, "unknown": 2}[disposition(page[:], pixel)])
        except BaseException:
            os._exit(3)
    status = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    check(status in (0, 1), "Indeterminate completion or unexpected page contents")
    return ("unchanged", "applied")[status]


def packet(pixel):
    check(type(pixel) is bytes and pixel in (b"POSI", CYAN), "Unknown pixel")
    return GPU[:12] + pixel + GPU[16:]


def trial(before, pixel=b"POSI"):
    host()
    payload = packet(pixel)
    fd = os.open(NODE, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        device(fd)
        target, page = buffer(fd, False)
        with page:
            check(page[:] == ZERO, "Destination was not empty")
            batch, commands = buffer(fd, True)
            with commands:
                commands[:len(payload)] = payload
                check(commands[:len(payload)] == payload, "Batch readback failed")
            exit_code = worker(fd, target, batch, before)
            if 0 < exit_code < 126:
                raise OSError(exit_code, os.strerror(exit_code))
            check(exit_code == -signal.SIGILL, f"Unexpected submitter exit {exit_code}")
            effect = observe(fd, target, page, pixel)
            check(effect == ("unchanged" if before else "applied"), "Unexpected effect")
            return dict(cut="before" if before else "after", submitter="SIGILL",
                        readback=effect, bytes_checked=PAGE)
    finally:
        os.close(fd)


def run(physical):
    host()
    check(worker(-1, 0, 0, False) == errno.EBADF, "Bad descriptor control failed")
    check(worker(-1, 0, 0, True) == -signal.SIGILL, "Expected an instruction fault")
    report = dict(cpu_hex=CPU.hex(), gpu_hex=GPU.hex(), controls=["EBADF", "SIGILL"])
    if physical:
        report.update(pci="8086:7d45", driver="i915", engine="BLT",
                      trials=[trial(True), trial(False)])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--physical", action="store_true", help="use the ThinkPad render node")
    print(json.dumps(run(parser.parse_args().physical), indent=2))
