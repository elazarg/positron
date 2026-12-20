"""Check Linux-visible continuity independently of the chosen backing."""
import base64
from contextlib import contextmanager
import errno
import fcntl
import gc
import hashlib
import io
import json
import mmap
import os
from pathlib import Path
import platform
import secrets
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import tty
import types
import unittest
from unittest.mock import patch

from bench.operator import unix_worker
from harness.elf import ElfImage
from harness.physical_media import RAM_BASE
from harness.worlds.unix import abi, files
from harness.worlds.unix.__main__ import Terminal
from harness.worlds.unix.assist import request, wait
from harness.worlds.unix.console import Console
from harness.worlds.unix.control import Control, Services, propose, send, stage
from harness.worlds.unix.files import INLINE, MAX_FDS, MAX_FILE, Node, Tree
from harness.worlds.unix.machine import BANK, FRAME, GATE, MASK, RELAY, ROOT, SLOTS, mailbox
from harness.worlds.unix.provider import FAULT_NOTES, Halt, Provider
from harness.worlds.unix.terminal import Display
from harness.worlds.unix.workshop import Failure, Guard, Program, Reply
from tests.test_elf import make_elf

SCRATCH = 2 << 20  # A writable guest address clear of the test image and its stack.
TABLE_DIGEST = "800f109f0fab2c3e9d723e6eddd3f36e90bfdb28f8b5dda17e4d650539e758e5"


def executable(*instructions, address=0x12000):
    body = struct.pack(f"<{len(instructions)}I", *instructions)
    return make_elf([{"paddr": address, "data": body}], entry=address)


def guest_file(binary, name="client"):
    data = "".join(f"\\{byte:03o}" for byte in binary)
    return f"printf '{data}' > {name}; chmod +x {name}"


# Enough RV64 to place boundary values in syscall registers.
A0, A1, A2, A3, A4, A5, A7, SP, ECALL = 10, 11, 12, 13, 14, 15, 17, 2, 0x73


def addi(rd, rs, value):
    return (value & 0xfff) << 20 | rs << 15 | rd << 7 | 0x13


def slli(rd, rs, shift):
    return shift << 20 | rs << 15 | 1 << 12 | rd << 7 | 0x13


def leave():
    """exit(a0), so the shell sees the low byte of the last result."""
    return addi(A7, 0, 93), ECALL


class WorkshopTests(unittest.TestCase):
    def test_astra_adapter_uses_structured_decisions_and_rejects_refusals_offline(self):
        decision = dict(action="stop", args=[], prediction="No further change.")
        body = dict(status="completed", output=[{"type": "reasoning"},
                    {"type": "message", "content": [{"type": "output_text", "text": json.dumps(decision)}]}])
        with patch.dict(os.environ, OPENAI_API_KEY="test"), patch("urllib.request.urlopen") as api:
            api.return_value = io.BytesIO(json.dumps(body).encode())
            self.assertEqual(unix_worker.astra({"mission": "stop"}), decision)
            request = json.loads(api.call_args.args[0].data)
            self.assertEqual(request["model"], "gpt-6.3-astra")
            self.assertFalse(request["store"])
            self.assertTrue(request["text"]["format"]["strict"])
            body["output"][1]["content"] = [{"type": "refusal"}]
            api.return_value = io.BytesIO(json.dumps(body).encode())
            with self.assertRaises(ValueError):
                unix_worker.astra({"mission": "stop"})

    def test_identity_includes_authority_and_requires_bounded_executable(self):
        code = base64.b64encode(executable(0x73))
        candidate = Program.decode("place,160", code)
        self.assertEqual(Program.decode("160,place", code).digest, candidate.digest)
        self.assertNotEqual(Program.decode("160", code).digest, candidate.digest)
        for keys in ("-1", "160,160", "place,place", "anything", ""):
            with self.assertRaises(ValueError):
                Program.decode(keys, code)
        for binary in (b"bad", executable(0x73, address=0), executable(0x73, address=1 << 20),
                       make_elf([{"paddr": 0x12000, "flags": 4, "data": b"xx"}], entry=0x12000)):
            with self.assertRaises(ValueError):
                Program.decode("160", base64.b64encode(binary))

    def test_owner_guard_matches_selected_bytes_and_shape(self):
        guard = Guard.parse({"result": 0, "index": 1, "size": 4, "bytes": {"1": "4142"}})
        guard.check(Reply(0, 1, b"1AB2"))
        guard.check(Reply(0, 1, b"9AB8"))
        for bad in (Reply(1, 1, b"1AB2"), Reply(0, 0, b"1AB2"), Reply(0, 1, b"1AB"),
                    Reply(0, 1, b"1AC2")):
            with self.assertRaises(Failure):
                guard.check(bad)


class NamespaceTests(unittest.TestCase):
    def setUp(self):
        self.tree = Tree(b"fixture")
        self.home = self.tree.home

    def test_old_open_file_survives_replacement_and_spill(self):
        old = self.tree.open(self.home, "file", os.O_CREAT | os.O_RDWR, 0o600)
        old.node.write(0, b"old")
        new = self.tree.create(self.home, "new", stat.S_IFREG | 0o600)
        new.write(0, b"new")
        self.tree.rename((self.home, "new"), (self.home, "file"), 0)
        old.node.write(INLINE, b"!")
        self.assertTrue(old.node.spilled)
        self.assertEqual(old.node.read(0, 4), b"old\0")
        self.assertEqual(old.node.links, 0)
        self.assertIs(self.tree.resolve(self.home, "file"), new)

    def test_renamed_cwd_and_failed_cycle(self):
        sub = self.tree.create(self.home, "one", stat.S_IFDIR | 0o755)
        self.tree.rename((self.home, "one"), (self.home, "two"), 0)
        with self.assertRaises(OSError):
            self.tree.rename((self.home, "two"), (sub, "loop"), 0)
        self.assertEqual(sub.path(), "/home/guest/two")

    def test_absolute_link_stays_in_session(self):
        self.tree.create(self.home, "test", stat.S_IFLNK | 0o777, target="/etc/passwd")
        self.assertTrue(self.tree.resolve(self.home, "../../home/guest/test").read(0, 10).startswith(b"guest:"))
        self.tree.create(self.home, "loop", stat.S_IFLNK | 0o777, target="loop")
        with self.assertRaises(OSError) as error:
            self.tree.resolve(self.home, "loop")
        self.assertEqual(error.exception.errno, errno.ELOOP)


class Ram:
    """Anonymous host memory in place of the QEMU RAM file."""

    def __init__(self):
        self.map = mmap.mmap(-1, 0x4000000 + (SLOTS + 1) * BANK)

    def write_u64(self, address, value):
        struct.pack_into("<Q", self.map, address - RAM_BASE, value)


class Notes:
    def __init__(self):
        self.notes = []

    def note(self, text, **fields):
        self.notes.append(dict(fields, text=text))

    def named(self, text):
        return [note for note in self.notes if note["text"] == text]


class Quiet:
    """A terminal with no reader and no input."""
    interactive = False

    def read(self, count):
        return None

    def write(self, data, stderr):
        return len(data)

    def ready(self):
        return False


class ProviderCase(unittest.TestCase):
    """Drive the provider without a machine. The test plays the relay."""

    def setUp(self):
        ram = Ram()
        self.addCleanup(ram.map.close)
        binary = make_elf([{"paddr": 0x10000, "data": struct.pack("<I", 0x73)}], entry=0x10000)
        self.log = Notes()
        self.world = Provider(ram, range(1, 4), binary, ElfImage.parse(binary), Quiet(),
                              self.log, lambda hart: None)
        self.world.launch(["sh"], [])
        self.world.trace, self.world.stderr = None, self.world.tasks[1].fds[2]
        self.shell = self.world.tasks[1]

    def call(self, task, nr, *args, services=Services):
        """Trap as the relay would. Return the guest's a0, or None while the call is pending."""
        frame = task.frame
        frame[1], frame[20] = 8, nr
        frame[13:19] = [value & MASK for value in args] + [0] * (6 - len(args))
        FRAME.pack_into(self.world.ram.map, mailbox(1) - RAM_BASE + 8, *frame)
        self.world.ram.write_u64(mailbox(1), 2)
        task.hart = task.last_hart = 1
        return self.resume(task, services)

    def resume(self, task, services=Services):
        self.world.step(task, services)
        if task.pending or task.pid not in self.world.tasks:
            return None
        return abi.s64(task.frame[13])

    def put(self, task, data, address=SCRATCH):
        task.mem.write(address, data)
        return address

    def open(self, task, name, flags=abi.O_CREAT | abi.O_RDWR):
        return self.call(task, 56, abi.AT_FDCWD, self.put(task, os.fsencode(name) + b"\0"), flags, 0o600)

    def fork(self, task=None):
        return self.world.tasks[self.call(task or self.shell, 220, abi.SIGCHLD, 0)]


class ExecAndBulk(ProviderCase):
    def test_removed_cwd_can_only_fail_before_the_old_image_is_replaced(self):
        proc = self.shell
        tree, home = self.world.tree, proc.cwd
        tree.create(home, "copy", stat.S_IFREG | 0o700).write(0, executable(*leave()))
        proc.cwd = tree.create(home, "gone", stat.S_IFDIR | 0o700)
        tree.remove(home, "gone", True)
        before = list(proc.frame)
        self.put(proc, b"live")
        with self.assertRaises(OSError) as error:
            self.world.execute(proc, "../copy", ["copy"], [])
        self.assertEqual(error.exception.errno, errno.ENOENT)
        self.assertEqual(proc.mem.read(SCRATCH, 4), b"live")
        self.assertEqual((proc.frame, proc.command), (before, ["sh"]))
        self.world.execute(proc, "/home/guest/copy", ["copy"], [])
        self.assertEqual(proc.frame[0], 0x12000)
        self.assertEqual(proc.executable, "/home/guest/copy")

    def test_bulk_transfer_uses_guest_flags_and_preflights_the_offset_destination(self):
        from worlds.unix import bulk

        proc = self.shell
        source = self.open(proc, "source")
        dest = self.open(proc, "dest")
        proc.fds[source].node.write(0, b"some")
        proc.frame[20] = 71
        proc.frame[13:17] = [dest, source, 0, 4]
        with patch.multiple(os, O_APPEND=8, O_WRONLY=8, O_ACCMODE=24):
            for flags, expected in ((abi.O_APPEND, errno.EINVAL), (abi.O_WRONLY, errno.EBADF)):
                handle = proc.fds[dest if flags == abi.O_APPEND else source]
                with patch.object(handle, "flags", flags), self.assertRaises(OSError) as error:
                    bulk.syscall(self.world, proc)
                self.assertEqual(error.exception.errno, expected)
            proc.frame[15] = self.put(proc, bytes(8))
            with patch.object(proc.mem, "code", {SCRATCH // 4096}), self.assertRaises(OSError) as error:
                bulk.syscall(self.world, proc)
            self.assertEqual(error.exception.errno, errno.EFAULT)
            self.assertEqual(proc.fds[dest].node.size, 0)
            self.assertEqual(bulk.syscall(self.world, proc), 4)
        self.assertEqual(proc.fds[dest].node.read(0, 4), b"some")
        self.assertEqual(proc.mem.read(SCRATCH, 8), struct.pack("<q", 4))


class TerminalOutput(unittest.TestCase):
    def test_split_text_and_cursor_controls_survive_but_terminal_queries_do_not(self):
        display = Display()
        raw = "aπ\t\x1b[2Cb\r\n\x1b[6n\x1b]test\x07\x9b".encode()
        for size in (1, 3, len(raw)):
            with self.subTest(size=size):
                rendered = b"".join(display.filter(raw[i:i+size]) for i in range(0, len(raw), size))
                self.assertTrue(rendered.startswith("aπ\t\x1b[2Cb\r\n".encode()), rendered)
                self.assertEqual(rendered.count(b"\x1b"), 1)
                self.assertNotIn(b"\x07", rendered)
                self.assertNotIn("\x9b".encode(), rendered)

    def test_redirected_output_preserves_the_bytes(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        data = bytes(range(256))
        self.assertEqual(Display().write(write, data), len(data))
        self.assertEqual(os.read(read, 256), data)

    def test_sigterm_restores_the_operator_terminal(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        before = termios.tcgetattr(slave)
        sample = """\
import signal
from harness.worlds.unix.__main__ import Terminal
with Terminal(True).connect():
    print("ready", flush=True)
    signal.pause()
"""
        with subprocess.Popen([sys.executable, "-c", sample], cwd=ROOT, stdin=slave,
                              stdout=subprocess.PIPE) as process:
            try:
                self.assertTrue(select.select([process.stdout], [], [], 10)[0])
                self.assertEqual(process.stdout.readline(), b"ready\n")
                self.assertNotEqual(termios.tcgetattr(slave), before)
                process.terminate()
                self.assertEqual(process.wait(10), 128 + signal.SIGTERM)
            finally:
                if process.poll() is None:
                    process.kill()
        self.assertEqual(termios.tcgetattr(slave), before)


class GuestAbiTests(ProviderCase):
    # RISC-V uses asm-generic. These literals are an independent copy of the
    # headers, so a changed table cannot agree with itself by construction.
    OPEN = dict(O_RDONLY=0, O_WRONLY=1, O_RDWR=2, O_ACCMODE=3, O_CREAT=0o100, O_EXCL=0o200,
                O_NOCTTY=0o400, O_TRUNC=0o1000, O_APPEND=0o2000, O_NONBLOCK=0o4000,
                O_DSYNC=0o10000, O_DIRECT=0o40000, O_LARGEFILE=0o100000, O_DIRECTORY=0o200000,
                O_NOFOLLOW=0o400000, O_NOATIME=0o1000000, O_CLOEXEC=0o2000000, O_PATH=0o10000000)
    ERRORS = dict(EPERM=1, ENOENT=2, ESRCH=3, EINTR=4, EIO=5, E2BIG=7, ENOEXEC=8, EBADF=9,
                  ECHILD=10, EAGAIN=11, ENOMEM=12, EACCES=13, EFAULT=14, EBUSY=16, EEXIST=17,
                  EXDEV=18, ENOTDIR=20, EISDIR=21, EINVAL=22, EMFILE=24, ENOTTY=25, EFBIG=27,
                  ENOSPC=28, ESPIPE=29, EPIPE=32, ERANGE=34, ENAMETOOLONG=36, ENOSYS=38,
                  ENOTEMPTY=39, ELOOP=40, EOVERFLOW=75)

    def test_guest_table_is_pinned_independently_of_the_host(self):
        self.assertEqual(abi.OPEN, self.OPEN)
        self.assertEqual({name: abi.ERRNO[name] for name in self.ERRORS}, self.ERRORS)
        self.assertEqual(len(set(abi.ERRNO.values())), len(abi.ERRNO))
        self.assertEqual(abi.IOCTL, dict(TCGETS=0x5401, TCSETS=0x5402, TCSETSW=0x5403, TCSETSF=0x5404,
                                         TIOCGPGRP=0x540f, TIOCSPGRP=0x5410, TIOCGWINSZ=0x5413,
                                         FIONREAD=0x541b))
        self.assertEqual(abi.POLL, dict(POLLIN=1, POLLPRI=2, POLLOUT=4, POLLERR=8, POLLHUP=16,
                                        POLLNVAL=32))
        self.assertEqual(abi.FCNTL, dict(F_DUPFD=0, F_GETFD=1, F_SETFD=2, F_GETFL=3, F_SETFL=4,
                                         F_DUPFD_CLOEXEC=1030, FD_CLOEXEC=1))
        self.assertEqual(abi.AT, dict(AT_FDCWD=-100, AT_SYMLINK_NOFOLLOW=0x100, AT_REMOVEDIR=0x200,
                                      AT_SYMLINK_FOLLOW=0x400, AT_EMPTY_PATH=0x1000))
        self.assertEqual(abi.SIGNAL, dict(SIGINT=2, SIGILL=4, SIGKILL=9, SIGSEGV=11, SIGPIPE=13,
                                          SIGTERM=15, SIGCHLD=17, SIGSTOP=19, SIGRTMAX=64))
        # The whole table, including the long errno tail, by digest.
        whole = json.dumps([sorted(table.items()) for table in (*abi.TABLES, abi.TERMIOS)])
        self.assertEqual(hashlib.sha256(whole.encode()).hexdigest(), TABLE_DIGEST)

    @unittest.skipUnless(sys.platform == "linux" and platform.machine() == "x86_64",
                         "the comparison is a statement about x86-64 Linux hosts")
    def test_no_guest_number_differs_on_an_x86_64_host(self):
        hosts = (os, errno, fcntl, select, termios, stat, signal, mmap)
        different, compared = {}, 0
        for table in (*abi.TABLES, abi.TERMIOS):
            for name, value in table.items():
                # A 64-bit libc hides O_LARGEFILE from programs. The kernel number stands.
                found = [getattr(host, name) for host in hosts if hasattr(host, name)
                         and name != "O_LARGEFILE"]
                compared += bool(found)
                if found and int(found[0]) != value:
                    different[name] = (int(found[0]), value)
        self.assertEqual(different, {})
        # How many names the host's modules define depends on the Python
        # version: 215 on 3.14, 214 on 3.13. The comparison must not be vacuous.
        self.assertGreaterEqual(compared, 210)
        self.assertTrue(abi.host_termios_matches())

    def test_open_flags_follow_the_guest_table_on_a_host_that_numbers_them_differently(self):
        tree = self.world.tree
        tree.create(self.shell.cwd, "file", stat.S_IFREG | 0o600)
        tree.create(self.shell.cwd, "dir", stat.S_IFDIR | 0o700)
        tree.create(self.shell.cwd, "link", stat.S_IFLNK | 0o777, target="file")
        # AArch64 Linux numbers. There O_NOFOLLOW is the generic O_LARGEFILE and
        # O_DIRECTORY is the generic O_DIRECT. Alpha moves the low flags as well.
        foreign = dict(O_DIRECTORY=0o40000, O_NOFOLLOW=0o100000, O_DIRECT=0o200000,
                       O_LARGEFILE=0o400000, O_CREAT=0o1000, O_TRUNC=0o2000, O_EXCL=0o4000,
                       O_NONBLOCK=0o4, O_APPEND=0o10, O_CLOEXEC=0o10000000)
        with patch.multiple(os, **foreign):
            self.assertEqual(self.open(self.shell, "file", abi.O_DIRECTORY), -abi.ENOTDIR)
            self.assertEqual(self.open(self.shell, "link", abi.O_NOFOLLOW), -abi.ELOOP)
            self.assertGreaterEqual(self.open(self.shell, "dir", abi.O_DIRECTORY), 3)
            followed = self.open(self.shell, "link", abi.O_LARGEFILE | abi.O_RDWR)
            self.assertIs(self.shell.fds[followed].node, tree.resolve(self.shell.cwd, "file"))
            self.assertEqual(self.open(self.shell, "file", abi.O_CREAT | abi.O_EXCL), -abi.EEXIST)
            made = self.open(self.shell, "new", abi.O_CREAT | abi.O_WRONLY | abi.O_APPEND | abi.O_CLOEXEC)
            self.assertIn(made, self.shell.cloexec)
            status = abi.O_ACCMODE | abi.O_APPEND | abi.O_NONBLOCK
            self.assertEqual(self.call(self.shell, 25, made, abi.F_GETFL) & status,
                             abi.O_WRONLY | abi.O_APPEND)
            self.assertEqual(self.call(self.shell, 25, made, abi.F_SETFL, abi.O_NONBLOCK), 0)
            self.assertEqual(self.call(self.shell, 25, made, abi.F_GETFL) & status,
                             abi.O_WRONLY | abi.O_NONBLOCK)

    def test_errors_reach_the_guest_in_guest_numbers(self):
        self.assertEqual(abi.guest_errno(None), abi.EIO)
        self.assertEqual(abi.guest_errno(9999), abi.EIO)
        # BSD numbering as an example of a host that disagrees.
        bsd = {35: "EAGAIN", 62: "ELOOP", 78: "ENOSYS", 63: "ENAMETOOLONG", 66: "ENOTEMPTY",
               45: "ENOTSUP", 11: "EDEADLK"}
        self.assertEqual([abi.guest_errno(code, bsd) for code in bsd], [11, 40, 38, 36, 39, 95, 35])
        self.world.tree.create(self.shell.cwd, "loop", stat.S_IFLNK | 0o777, target="loop")
        with patch.multiple(errno, ELOOP=62, ENOSYS=78,
                            errorcode={**errno.errorcode, 62: "ELOOP", 78: "ENOSYS"}):
            self.assertEqual(self.open(self.shell, "loop", abi.O_RDONLY), -40)
            self.assertEqual(self.call(self.shell, 1000), -38)
        self.assertEqual(self.world.unimplemented[1000], 1)

    def test_terminal_requests_use_host_numbers_and_refuse_a_foreign_termios(self):
        terminal, calls = Terminal(True), []
        terminal.input = 7
        reply = bytes(range(36))
        with patch("fcntl.ioctl", lambda fd, op, arg: calls.append((fd, op, bytes(arg))) or reply[:len(arg)]):
            with patch.dict(abi.HOST_IOCTL, {abi.TCGETS: 0x402c7413, abi.TCSETS: 0x802c7414}):
                self.assertEqual(terminal.ioctl(self.shell.mem, abi.TCGETS, SCRATCH), 0)
                self.assertEqual(terminal.ioctl(self.shell.mem, abi.TCSETS, SCRATCH), 0)
            self.assertEqual(calls, [(7, 0x402c7413, bytes(36)), (7, 0x802c7414, reply)])
            self.assertEqual(self.shell.mem.read(SCRATCH, 36), reply)
            for operation in (abi.TIOCSPGRP, 0x5459, 0):
                with self.assertRaises(OSError) as refused:
                    terminal.ioctl(self.shell.mem, operation, SCRATCH)
                self.assertEqual(refused.exception.errno, errno.ENOTTY)
            # A host with another termios layout must not exchange raw bytes.
            with patch.object(abi, "host_termios_matches", lambda: False):
                with self.assertRaises(OSError):
                    terminal.ioctl(self.shell.mem, abi.TCGETS, SCRATCH)
                self.assertEqual(terminal.ioctl(self.shell.mem, abi.TIOCGWINSZ, SCRATCH), 0)
        self.assertFalse(abi.host_termios_matches(types.SimpleNamespace(**{**abi.TERMIOS, "ICANON": 0x100})))
        self.assertFalse(abi.host_termios_matches(types.SimpleNamespace()))


class ProviderBoundaryTests(ProviderCase):
    def setUp(self):
        super().setUp()
        self.fd = self.open(self.shell, "file")
        self.put(self.shell, b"data", SCRATCH + 4096)
        self.assertEqual(self.call(self.shell, 64, self.fd, SCRATCH + 4096, 4), 4)
        self.node = self.shell.fds[self.fd].node

    def healthy(self):
        """The supervisor still serves the shell, and no call escaped its errno path."""
        self.assertEqual(self.call(self.shell, 172), 1)
        self.assertEqual(self.world.fault_counts, {}, list(self.world.faults))

    def test_file_offsets_at_the_representable_limits(self):
        pread = lambda offset: self.call(self.shell, 67, self.fd, SCRATCH, 4, offset)
        self.assertEqual(pread(0), 4)
        self.assertEqual(self.shell.mem.read(SCRATCH, 4), b"data")
        for offset in (4, MAX_FILE, (1 << 62), (1 << 63) - 1):
            self.assertEqual(pread(offset), 0, hex(offset))
        for offset in (1 << 63, (1 << 64) - 1):
            self.assertEqual(pread(offset), -abi.EINVAL, hex(offset))
            self.assertEqual(self.call(self.shell, 68, self.fd, SCRATCH, 4, offset), -abi.EINVAL)
        self.assertEqual(self.call(self.shell, 68, self.fd, SCRATCH, 4, (1 << 63) - 1), -abi.EFBIG)
        self.assertEqual(self.call(self.shell, 68, self.fd, SCRATCH, 4, MAX_FILE - 3), -abi.EFBIG)

        seek = lambda offset, whence: self.call(self.shell, 62, self.fd, offset, whence)
        self.assertEqual(seek((1 << 63) - 1, 0), (1 << 63) - 1)
        self.assertEqual(self.call(self.shell, 63, self.fd, SCRATCH, 4), 0)
        self.assertEqual(self.call(self.shell, 64, self.fd, SCRATCH, 4), -abi.EFBIG)
        self.assertEqual(seek(1, 1), -abi.EOVERFLOW)
        self.assertEqual(seek(-1, 0), -abi.EINVAL)
        self.assertEqual(seek(1 << 63, 2), -abi.EINVAL)
        self.assertEqual(seek(0, 3), -abi.EINVAL)
        self.assertEqual(self.shell.fds[self.fd].offset, (1 << 63) - 1)

        self.assertEqual(self.call(self.shell, 46, self.fd, -1), -abi.EINVAL)
        self.assertEqual(self.call(self.shell, 46, self.fd, 1 << 62), -abi.EFBIG)
        self.assertEqual((self.node.size, self.node.read(0, 8)), (4, b"data"))
        self.healthy()

    def test_file_mappings_at_the_representable_limits(self):
        mapped = lambda length, offset, flags=2: self.call(self.shell, 222, 0, length, 3, flags, self.fd, offset)
        address = mapped(4096, 0)
        self.assertEqual(self.shell.mem.read(address, 5), b"data\0")
        beyond = mapped(4096, 4096)
        self.assertEqual(self.shell.mem.read(beyond, 4096), bytes(4096))
        self.assertEqual(mapped(4096, 1 << 63), -abi.EOVERFLOW)
        self.assertEqual(mapped(4096, (1 << 63) - 4096), -abi.EOVERFLOW)
        self.assertEqual(mapped(4096, (1 << 64) - 4096), -abi.EOVERFLOW)
        self.assertEqual(mapped(4096, 1), -abi.EINVAL)
        self.assertEqual(mapped(0, 0), -abi.EINVAL)
        self.assertEqual(mapped((1 << 64) - 1, 0), -abi.ENOMEM)
        self.assertEqual(mapped(4096, 0, 0x22 | abi.MAP_FIXED), -abi.ENOMEM)
        self.assertEqual(self.call(self.shell, 222, 0, 4096, 3, 2, 99, 0), -abi.EBADF)
        self.assertEqual(sorted(self.shell.mappings), sorted([address, beyond]))
        for start, length in ((address + 1, 4096), (address, 0), (address, 1 << 63), (1 << 63, 4096)):
            self.assertEqual(self.call(self.shell, 215, start, length), -abi.EINVAL)
        self.assertEqual(self.call(self.shell, 215, address, 4096), 0)
        self.assertEqual(list(self.shell.mappings), [beyond])
        self.healthy()

    def test_counts_descriptors_and_vectors_are_checked_before_any_effect(self):
        shell, call = self.shell, self.call
        # Descriptor numbers are ints. Linux reads the low half of the register.
        self.assertEqual(call(shell, 57, (1 << 63) | 77), -abi.EBADF)
        self.assertEqual(call(shell, 57, -1), -abi.EBADF)
        self.assertEqual(call(shell, 24, self.fd, (1 << 40) | self.fd, 0), -abi.EINVAL)
        self.assertEqual(call(shell, 24, self.fd, MAX_FDS, 0), -abi.EBADF)
        self.assertEqual(call(shell, 24, self.fd, (1 << 63) - 1, 0), -abi.EBADF)
        self.assertEqual(call(shell, 24, self.fd, 9, 1), -abi.EINVAL)
        self.assertEqual(call(shell, 25, self.fd, abi.F_DUPFD, 1 << 63), -abi.EINVAL)
        self.assertEqual(call(shell, 25, self.fd, abi.F_DUPFD, MAX_FDS), -abi.EINVAL)
        self.assertEqual(call(shell, 80, (1 << 32) + self.fd, SCRATCH), 0)
        self.assertEqual(sorted(shell.fds), [0, 1, 2, self.fd])

        # One bad vector refuses the whole transfer. The offset does not move.
        self.assertEqual(call(shell, 62, self.fd, 0, 0), 0)
        self.put(shell, struct.pack("<4Q", SCRATCH + 8192, 2, SCRATCH, 1 << 63))
        self.assertEqual(call(shell, 65, self.fd, SCRATCH, 2), -abi.EINVAL)
        self.put(shell, struct.pack("<4Q", SCRATCH + 8192, 2, BANK - 1, 2))
        self.assertEqual(call(shell, 65, self.fd, SCRATCH, 2), -abi.EFAULT)
        self.assertEqual(shell.fds[self.fd].offset, 0)
        self.put(shell, struct.pack("<4Q", SCRATCH + 8192, 2, SCRATCH + 8200, 2))
        self.assertEqual(call(shell, 65, self.fd, SCRATCH, 2), 4)
        self.assertEqual(shell.mem.read(SCRATCH + 8192, 2) + shell.mem.read(SCRATCH + 8200, 2), b"data")
        for count in (abi.IOV_MAX + 1, 1 << 31, 1 << 63, MASK):
            self.assertEqual(call(shell, 65, self.fd, SCRATCH, count), -abi.EINVAL)
            self.assertEqual(call(shell, 66, self.fd, SCRATCH, count), -abi.EINVAL)
        for count in (BANK, 1 << 31, 1 << 63, MASK):
            self.assertEqual(call(shell, 63, self.fd, SCRATCH, count), -abi.EFAULT)
            self.assertEqual(call(shell, 64, self.fd, SCRATCH, count), -abi.EFAULT)
            self.assertEqual(call(shell, 278, SCRATCH, count, 0), -abi.EFAULT)
        for address in (0, BANK - 2, 1 << 63, MASK):
            self.assertEqual(call(shell, 63, self.fd, address, 4), -abi.EFAULT)
            self.assertEqual(call(shell, 64, self.fd, address, 4), -abi.EFAULT)
        self.assertEqual(shell.fds[self.fd].offset, 4)
        self.assertEqual((self.node.size, self.node.read(0, 8)), (4, b"data"))

        # A pipe keeps its bytes when the destination is refused.
        self.assertEqual(call(shell, 59, SCRATCH, 0), 0)
        reader, writer = struct.unpack("<ii", shell.mem.read(SCRATCH, 8))
        self.assertEqual(call(shell, 64, writer, SCRATCH + 4096, 4), 4)
        self.assertEqual(call(shell, 63, reader, MASK - 1, 4), -abi.EFAULT)
        self.assertEqual(call(shell, 67, reader, SCRATCH, 4, 0), -abi.ESPIPE)
        self.assertEqual(call(shell, 63, reader, SCRATCH, 4), 4)
        self.assertEqual(call(shell, 59, SCRATCH, 1 << 40 | 1), -abi.EINVAL)
        self.assertEqual(call(shell, 59, 0, 0), -abi.EFAULT)
        self.assertEqual(len(shell.fds), 6)

        # Directory position, poll results and signal state follow the same rule.
        directory = self.open(shell, ".", abi.O_DIRECTORY)
        self.assertEqual(call(shell, 61, directory, BANK - 64, 4096), -abi.EFAULT)
        self.assertEqual(shell.fds[directory].offset, 0)
        self.assertGreater(call(shell, 61, directory, SCRATCH, 4096), 0)
        self.put(shell, struct.pack("<ihh", self.fd, abi.POLLIN, 0x55))
        self.assertEqual(call(shell, 73, SCRATCH, MAX_FDS + 1, 0), -abi.EINVAL)
        self.assertEqual(call(shell, 73, SCRATCH, 2, BANK), -abi.EFAULT)
        self.assertEqual(shell.mem.read(SCRATCH + 6, 2), b"\x55\0")
        self.assertEqual(call(shell, 73, SCRATCH, 1, 0), 1)
        self.assertEqual(shell.mem.read(SCRATCH + 6, 2), struct.pack("<h", abi.POLLIN))
        for number in (0, 65, 1 << 31, 1 << 63, MASK):
            self.assertEqual(call(shell, 134, number, SCRATCH, 0, 8), -abi.EINVAL)
        self.assertEqual(call(shell, 134, abi.SIGKILL, SCRATCH, 0, 8), -abi.EINVAL)
        self.assertEqual(call(shell, 134, abi.SIGINT, BANK, SCRATCH, 8), -abi.EFAULT)
        self.assertEqual(shell.dispositions, {})
        self.assertEqual(call(shell, 135, 3, SCRATCH, SCRATCH + 64, 8), -abi.EINVAL)
        self.assertEqual(call(shell, 154, 0, -5), -abi.EINVAL)
        self.assertEqual(shell.group, 1)
        self.world.tree.create(shell.cwd, "link", stat.S_IFLNK | 0o777, target="file")
        self.put(shell, b"link\0", SCRATCH + 256)
        for size in (0, -1, 1 << 31):
            self.assertEqual(call(shell, 78, abi.AT_FDCWD, SCRATCH + 256, SCRATCH, size), -abi.EINVAL)
        self.assertEqual(call(shell, 78, abi.AT_FDCWD, SCRATCH + 256, SCRATCH, 2), 2)
        self.healthy()

    def test_a_refused_open_neither_creates_nor_truncates(self):
        while len(self.shell.fds) < MAX_FDS:
            self.assertGreater(self.call(self.shell, 23, self.fd), 0)
        self.assertEqual(self.open(self.shell, "created"), -abi.EMFILE)
        self.assertEqual(self.open(self.shell, "file", abi.O_TRUNC | abi.O_WRONLY), -abi.EMFILE)
        self.assertNotIn("created", self.shell.cwd.children)
        self.assertEqual(self.node.read(0, 8), b"data")
        self.healthy()

    CALLS = (17, 23, 24, 25, 29, 34, 35, 36, 37, 38, 43, 44, 45, 46, 48, 49, 50, 52, 53, 56, 57, 59,
             61, 62, 63, 64, 65, 66, 67, 68, 73, 78, 79, 80, 88, 93, 94, 96, 99, 101, 113, 114, 115,
             123, 124, 129, 133, 134, 135, 139, 144, 146, 154, 155, 156, 158, 160, 166, 169, 172,
             173, 174, 175, 176, 177, 178, 179, 214, 215, 216, 220, 221, 222, 226, 233, 259, 260,
             261, 276, 278, 439, 71, 1000)
    # No value is a signal that kill accepts, so the shell outlives the sweep.
    EDGES = (0, 1, 3, 0x7fffffff, 0x80000000, 0xffffffff, 1 << 32, (1 << 63) - 1, 1 << 63, MASK,
             MASK - 99, SCRATCH, BANK - 1, BANK)

    def test_no_argument_value_escapes_the_errno_path(self):
        self.put(self.shell, b"file\0".ljust(64, b"\0") + struct.pack("<4Q", SCRATCH, 8, SCRATCH, 1 << 63))
        calls = 0
        bases = ((0,) * 6, (SCRATCH,) * 6, (self.fd, SCRATCH, 8, 0, 0, 0),
                 (abi.AT_FDCWD, SCRATCH, SCRATCH, SCRATCH, 0, 0))
        for nr in self.CALLS:
            for base in bases:
                # Earlier calls may have renamed, linked or closed anything. Start each
                # series from the same descriptors, name and mode.
                self.shell.cwd.children = {"file": self.node}
                self.node.mode = stat.S_IFREG | 0o600
                worker = self.fork()
                for position in range(7):
                    for edge in self.EDGES:
                        args = [edge] * 6 if position == 6 else list(base)
                        if position < 6:
                            args[position] = edge
                        if worker.pid not in self.world.tasks:
                            worker = self.fork()
                        result = self.call(worker, nr, *args)
                        calls += 1
                        if result is None and worker.pid in self.world.tasks:
                            # Still blocked. A real caller would be interrupted or wait.
                            worker.pending, worker.deadline, worker.suspended = False, None, None
                        for task in list(self.world.tasks.values()):
                            if task is not worker and task is not self.shell:
                                self.world.finish(task, abi.SIGKILL)
                        if self.world.fault_counts:
                            self.fail(f"call {nr} with {[hex(a) for a in args]} left the errno path: "
                                      f"{self.world.faults[-1]}")
                if worker.pid in self.world.tasks:
                    self.world.finish(worker, abi.SIGKILL)
                self.shell.children.clear()
        self.assertEqual(calls, len(self.CALLS) * len(bases) * 7 * len(self.EDGES))
        self.assertLessEqual(self.world.tree.free(), files.VOLUME_SIZE)
        self.assertEqual(sorted(self.world.tasks), [1])
        self.healthy()

    def test_an_unexpected_exception_faults_one_call_and_is_recorded(self):
        worker = self.fork()
        pread = lambda task: self.call(task, 67, self.fd, SCRATCH, 4, 0)
        self.assertEqual(pread(worker), 4)
        self.assertEqual((self.world.fault_counts, self.log.named("provider fault")), ({}, []))
        def defect(node, offset, count):
            raise OverflowError("guest path /home/guest/private")

        with patch.object(Node, "read", defect):
            self.assertEqual(pread(worker), -abi.EIO)
        note, = self.log.named("provider fault")
        self.assertEqual((note["pid"], note["nr"], note["error"], note["guest_result"], note["provider"]),
                         (worker.pid, 67, "OverflowError", "EIO", "initial"))
        self.assertEqual([entry.split(" ")[1] for entry in note["where"]],
                         ["syscall", "transfer", "read", "defect"])
        self.assertTrue(note["where"][2].startswith("provider.py:"), note)
        # The transcript names the defect, never guest text or register values.
        self.assertNotIn("private", json.dumps(note))
        self.assertNotIn("args", note)
        kept = self.world.faults[-1]
        self.assertEqual((kept["detail"], kept["args"][:4]),
                         ("guest path /home/guest/private", [self.fd, SCRATCH, 4, 0]))
        self.assertEqual(self.world.fault_counts, {67: 1})
        # The faulted task, the other task and the file all remain usable.
        self.assertEqual(pread(worker), 4)
        self.assertEqual(self.call(self.shell, 172), 1)
        self.assertEqual(sorted(self.world.tasks), [1, worker.pid])
        self.assertEqual(self.node.read(0, 4), b"data")

    def test_fault_notes_are_bounded_and_the_count_stays_complete(self):
        def defect(node, offset, count):
            raise KeyError("x")

        with patch.object(Node, "read", defect):
            for _ in range(FAULT_NOTES + 9):
                self.assertEqual(self.call(self.shell, 67, self.fd, SCRATCH, 4, 0), -abi.EIO)
        notes = self.log.named("provider fault")
        self.assertEqual(len(notes), FAULT_NOTES)
        self.assertEqual([note["last_note"] for note in notes], [False] * (FAULT_NOTES - 1) + [True])
        self.assertEqual(self.world.fault_counts, {67: FAULT_NOTES + 9})
        self.assertEqual(self.world.faults[-1]["seq"], FAULT_NOTES + 9)

    def test_a_lost_journal_entry_still_stops_the_supervisor(self):
        class Journal:
            history = types.SimpleNamespace(seq=0)

            def record(self, **event):
                raise ValueError("Cannot record Unix contract event")

        self.world.contract = Journal()
        before = (sorted(self.world.tasks), self.world.next_pid, sorted(self.world.tree.proc.children))
        with self.assertRaisesRegex(Halt, "Cannot record Unix contract event"):
            self.call(self.shell, 220, abi.SIGCHLD, 0)
        self.assertEqual((sorted(self.world.tasks), self.world.next_pid,
                          sorted(self.world.tree.proc.children)), before)
        self.assertEqual(self.world.fault_counts, {})


class ForkTests(ProviderCase):
    def setUp(self):
        super().setUp()
        self.fd = self.open(self.shell, "file")
        self.assertEqual(self.call(self.shell, 59, SCRATCH, 0), 0)
        self.reader, self.writer = struct.unpack("<ii", self.shell.mem.read(SCRATCH, 8))
        self.put(self.shell, b"parent", SCRATCH + 4096)

    def state(self):
        gc.collect()
        world = self.world
        return dict(tasks=sorted(world.tasks), next_pid=world.next_pid, forks=world.forks,
                    proc=sorted(world.tree.proc.children), slots=sorted(t.mem.slot for t in world.tasks.values()),
                    descriptors={fd: id(handle) for fd, handle in self.shell.fds.items()},
                    children=dict(self.shell.children), free=world.tree.free(),
                    peer=world.pipe_peer(self.shell.fds[self.reader]),
                    nodes=sorted(world.tree.nodes))

    def check_next_fork(self, before):
        child = self.fork()
        self.assertEqual(child.pid, before["next_pid"])
        self.assertEqual(self.world.next_pid, before["next_pid"] + 1)
        self.assertNotIn(child.mem.slot, before["slots"])
        self.assertEqual(child.mem.read(SCRATCH + 4096, 6), b"parent")
        entry = self.world.tree.proc.children[str(child.pid)]
        self.assertEqual(sorted(entry.children), ["cmdline", "comm", "exe", "stat"])
        self.assertEqual(entry.children["stat"].read(0, 64).split()[:4],
                         [str(child.pid).encode(), b"(sh)", b"R", b"1"])
        # The table holds exactly the tasks that exist, so a closed pipe reaches EOF.
        self.world.finish(child, abi.SIGKILL)
        self.assertEqual(self.call(self.shell, 57, self.writer), 0)
        self.assertEqual(self.call(self.shell, 63, self.reader, SCRATCH, 1), 0)

    def test_a_full_volume_refuses_user_bytes_and_leaves_fork_whole(self):
        before = self.state()
        used = files.VOLUME_SIZE - self.world.tree.free()
        with patch.object(files, "VOLUME_SIZE", used):
            self.assertEqual(self.world.tree.free(), 0)
            # The simulated volume really is full for the guest.
            self.assertEqual(self.call(self.shell, 64, self.fd, SCRATCH + 4096, 6), -abi.ENOSPC)
            child = self.fork()
            self.assertEqual((child.pid, self.world.next_pid), (before["next_pid"], before["next_pid"] + 1))
            self.assertEqual(sorted(self.world.tree.proc.children[str(child.pid)].children),
                             ["cmdline", "comm", "exe", "stat"])
            # exec and a process group change publish the same metadata.
            self.assertEqual(self.call(child, 154, 0, 0), 0)
            self.assertEqual(child.group, child.pid)
            self.assertEqual(self.call(child, 221, self.put(child, b"/bin/busybox\0"), 0, 0), 0)
            self.assertEqual((child.frame[0], child.command), (0x10000, ["/bin/busybox"]))
            self.world.finish(child, abi.SIGKILL)
            self.shell.children.clear()
            self.check_next_fork(dict(before, next_pid=before["next_pid"] + 1))

    def failing_publication(self, error, *args):
        """Fail after the child's directory and first file exist, as a full volume did."""
        original, calls = self.world.tree.add, []

        def add(path, *rest, **kwargs):
            calls.append(path)
            if len(calls) == 3:
                # A fresh exception each time. A reused one would keep the frames alive.
                raise error(*args)
            return original(path, *rest, **kwargs)

        return patch.object(self.world.tree, "add", add)

    def test_fork_that_fails_at_any_stage_leaves_no_trace(self):
        stages = {
            "no free slot": (patch.object(self.world, "allocate", side_effect=OSError(errno.EAGAIN, "slots")),
                             -abi.EAGAIN, 0),
            "metadata refused": (self.failing_publication(OSError, errno.ENOSPC, "volume full"), -abi.ENOSPC, 0),
            "provider defect": (self.failing_publication(RuntimeError, "defect"), -abi.EIO, 1),
            "copy defect": (patch("harness.worlds.unix.machine.Memory.copy_from",
                                  side_effect=MemoryError()), -abi.EIO, 2),
        }
        before = self.state()
        for name, (failure, expected, faults) in stages.items():
            with self.subTest(stage=name):
                with failure:
                    self.assertEqual(self.call(self.shell, 220, abi.SIGCHLD, 0), expected)
                self.assertEqual(self.state(), before)
                self.assertEqual(sum(self.world.fault_counts.values()), faults)
                self.assertFalse(any(task.parent == 1 for task in self.world.tasks.values()))
                self.assertEqual(self.call(self.shell, 260, -1, 0, abi.WNOHANG), -abi.ECHILD)
        self.assertEqual(self.shell.mem.read(SCRATCH + 4096, 6), b"parent")
        self.check_next_fork(before)

    def test_a_refused_group_change_keeps_the_old_group(self):
        child = self.fork()
        with patch.object(self.world, "publish_process", side_effect=OSError(errno.ENOSPC, "refused")):
            self.assertEqual(self.call(child, 154, 0, 0), -abi.ENOSPC)
        self.assertEqual(child.group, 1)
        self.assertEqual(self.call(child, 154, 0, 0), 0)
        self.assertEqual(child.group, child.pid)


class Permissive:
    """A workshop with no owner guard."""

    def check(self, nr, reply):
        pass


class ControllerReplyTests(ProviderCase):
    UNAME = 160

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.control = Control(Path(temp.name), [], Permissive())
        self.reply = bytes(range(200))

    def hold(self, destination, ms=5000, task=None):
        self.control.request(self.world, ["watch", str(self.control.revision), str(self.UNAME), str(ms)])
        self.assertIsNone(self.call(task or self.shell, self.UNAME, destination, services=self.control))
        held = self.control.question()
        self.assertEqual(held["request"][0], self.UNAME)
        return held["id"]

    def answer(self, token, value=0):
        return self.control.request(self.world, ["answer", str(self.control.revision), token, str(value),
                                                 "0", self.reply.hex()])

    def only_event(self, token):
        event, = [e for e in self.control.outcomes if e.get("id") == token]
        self.assertEqual(self.log.named("controller reply"), [dict(event, text="controller reply")])
        self.assertEqual(self.control.releases, 1)
        self.assertIsNone(self.control.held)
        self.assertIsNone(self.control.reply)
        self.assertEqual(self.control.delivering, {})
        return event

    def test_valid_destination_records_choice_then_delivery(self):
        token = self.hold(SCRATCH)
        self.answer(token)
        chosen = dict(value=0, index=0, size=200, sha256=hashlib.sha256(self.reply).hexdigest())
        self.assertEqual(self.log.named("controller reply chosen"),
                         [dict(text="controller reply chosen", id=token, nr=self.UNAME, chosen=chosen)])
        # Chosen is not yet delivered. Nothing claims an outcome before the guest has one.
        self.assertEqual((list(self.control.outcomes), self.log.named("controller reply")), ([], []))
        self.assertEqual(self.resume(self.shell, self.control), 0)
        self.assertEqual(self.shell.mem.read(SCRATCH, 200), self.reply)
        event = self.only_event(token)
        self.assertEqual((event["outcome"], event["chosen"]), ("answered", chosen))
        self.assertEqual(event["delivered"], dict(value=0, errno=None, copied=200))
        self.assertNotIn(self.reply.hex()[:32], json.dumps(self.log.notes))

    def test_invalid_destination_shows_chosen_reply_and_delivered_efault(self):
        for destination in (0, BANK - 8, 1 << 63):
            with self.subTest(destination=hex(destination)):
                self.control.releases = 0
                self.log.notes.clear()
                token = self.hold(destination)
                self.answer(token, 7)
                self.assertEqual(self.resume(self.shell, self.control), -abi.EFAULT)
                event = self.only_event(token)
                self.assertEqual(event["outcome"], "delivery failed")
                self.assertEqual(event["chosen"]["value"], 7)
                self.assertEqual(event["delivered"], dict(value=-abi.EFAULT, errno="EFAULT", copied=0))
                # The answer is spent. It cannot be delivered or recorded a second time.
                with self.assertRaisesRegex(ValueError, "no matching request"):
                    self.answer(token, 7)
                self.assertEqual(self.call(self.shell, self.UNAME, SCRATCH, services=self.control), 0)
                self.assertEqual(self.shell.mem.read(SCRATCH, 5), b"Linux")
                self.assertEqual(self.control.releases, 1)

    def test_a_reply_whose_value_is_the_error_still_shows_the_missing_copy(self):
        token = self.hold(0)
        self.answer(token, -abi.EFAULT)
        self.assertEqual(self.resume(self.shell, self.control), -abi.EFAULT)
        event = self.only_event(token)
        self.assertEqual((event["outcome"], event["delivered"]["copied"], event["chosen"]["size"]),
                         ("delivery failed", 0, 200))

    def test_every_other_path_releases_the_hold_once_and_the_provider_serves_the_call(self):
        def expire(token):
            time.sleep(.02)

        paths = {
            "cancelled": lambda token: self.control.request(
                self.world, ["cancel", str(self.control.revision)]),
            "missed deadline": expire,
            "revision changed": lambda token: self.control.change(self.world, "keep", "initial"),
        }
        for outcome, act in paths.items():
            with self.subTest(outcome=outcome):
                self.control.releases = 0
                self.log.notes.clear()
                token = self.hold(SCRATCH, ms=10 if act is expire else 5000)
                self.assertIsNone(self.resume(self.shell, self.control))
                act(token)
                self.assertEqual(self.resume(self.shell, self.control), 0)
                self.assertEqual(self.shell.mem.read(SCRATCH, 5), b"Linux")
                event = self.only_event(token)
                self.assertEqual((event["outcome"], event["chosen"], event["delivered"]),
                                 (outcome, None, None))
                with self.assertRaisesRegex(ValueError, "no matching request"):
                    self.answer(token)
                self.assertEqual(self.resume(self.shell, self.control), 0)
                self.assertEqual(self.control.releases, 1)

    def test_an_installed_program_reply_to_a_bad_destination_is_recorded_as_undelivered(self):
        program = Program.decode(str(self.UNAME), base64.b64encode(executable(0x73)))
        self.control.implementations[program.digest] = program
        self.control.committed.append(program.digest)
        self.control.workshop.run = lambda program, words, task: Reply(0, 0, self.reply)
        self.assertEqual(self.call(self.shell, self.UNAME, SCRATCH, services=self.control), 0)
        self.assertEqual(self.shell.mem.read(SCRATCH, 200), self.reply)
        self.assertEqual([e["outcome"] for e in self.control.outcomes], ["returned"])
        self.assertEqual(self.call(self.shell, self.UNAME, 0, services=self.control), -abi.EFAULT)
        returned, undelivered = list(self.control.outcomes)[1:]
        self.assertEqual((returned["outcome"], undelivered["outcome"], undelivered["digest"]),
                         ("returned", "delivery failed", program.digest))
        self.assertEqual(undelivered["delivered"], dict(value=-abi.EFAULT, errno="EFAULT", copied=0))
        self.assertEqual(undelivered["chosen"]["size"], 200)
        self.assertEqual(self.world.provider_counts["rv64_undelivered"], 1)
        self.assertEqual(self.log.named("RV64 provider")[-1]["outcome"], "delivery failed")

    def test_a_caller_that_dies_is_never_recorded_as_answered(self):
        for answered in (False, True):
            with self.subTest(answered=answered):
                self.control.releases = 0
                self.log.notes.clear()
                worker = self.fork()
                token = self.hold(SCRATCH, task=worker)
                if answered:
                    self.answer(token)
                self.world.finish(worker, abi.SIGKILL)
                self.control.tick(self.world)
                self.control.tick(self.world)
                event = self.only_event(token)
                self.assertEqual((event["outcome"], event["delivered"]), ("caller gone", None))
                self.assertEqual(event["chosen"] is not None, answered)

    def test_a_caller_lost_between_choice_and_delivery_is_not_answered(self):
        worker = self.fork()
        token = self.hold(SCRATCH, task=worker)
        self.answer(token)
        # As when another layer keeps the call pending after the reply was applied.
        self.assertEqual(self.control.provide(self.world, worker), 0)
        self.assertEqual(list(self.control.outcomes), [])
        self.world.finish(worker, abi.SIGKILL)
        self.control.tick(self.world)
        event = self.only_event(token)
        self.assertEqual((event["outcome"], event["delivered"], event["chosen"]["size"]),
                         ("caller gone", None, 200))

    def test_a_result_changed_after_the_choice_is_reported_as_delivered(self):
        token = self.hold(SCRATCH)
        self.answer(token, 5)

        class Later(Services):
            """Stands for a policy that replaces the value on its way to the caller."""
            settled = self.control.settled

            @staticmethod
            def syscall(world, task):
                return self.control.provide(world, task) + 1

        self.assertEqual(self.resume(self.shell, Later), 6)
        event = self.only_event(token)
        self.assertEqual((event["outcome"], event["chosen"]["value"], event["delivered"]["value"]),
                         ("delivery failed", 5, 6))

    def test_an_accepted_answer_outlives_the_decision_deadline(self):
        token = self.hold(SCRATCH, ms=10)
        self.answer(token)
        time.sleep(.03)
        self.control.tick(self.world)
        self.assertEqual(self.resume(self.shell, self.control), 0)
        self.assertEqual(self.only_event(token)["outcome"], "answered")

    def test_controller_disconnect_cannot_leave_or_repeat_a_hold(self):
        with self.control:
            def client(packet):
                with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
                    conn.connect(str(self.control.path))
                    if packet is not None:
                        conn.sendall(json.dumps(packet).encode())
                    # Gone before any reply can be read.
                self.control.next_check = 0
                self.control.poll(self.world)

            token = self.hold(SCRATCH)
            client(["answer", "0", token, "0", "0", self.reply.hex()])
            client(["answer", "0", token, "0", "0", self.reply.hex()])
            self.assertEqual(self.resume(self.shell, self.control), 0)
            self.assertEqual(self.shell.mem.read(SCRATCH, 200), self.reply)
            self.assertEqual(self.only_event(token)["outcome"], "answered")

            # A controller that connects and leaves without deciding.
            self.control.releases = 0
            self.log.notes.clear()
            token = self.hold(SCRATCH + 4096, ms=10)
            client(None)
            self.assertIsNotNone(self.control.held)
            time.sleep(.03)
            self.assertEqual(self.resume(self.shell, self.control), 0)
            self.assertEqual(self.shell.mem.read(SCRATCH + 4096, 5), b"Linux")
            self.assertEqual(self.only_event(token)["outcome"], "missed deadline")


class ConsoleForegroundTests(ProviderCase):
    TTY = 0

    def attach(self):
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        console = Console(ours, Terminal)
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        tty.setraw(slave)
        os.set_blocking(master, False)
        os.set_blocking(slave, False)
        console.tty.master, console.tty.input, console.tty.output = master, slave, slave
        console.confirmed = console.interactive = True
        self.world.launch(["sh", "-i"], [], console=console)
        return console, theirs, self.world.tasks[console.pid]

    def job(self, shell):
        """Start a foreground job the way an interactive shell does."""
        self.world.terminal = shell.console or self.world.terminal
        worker = self.fork(shell)
        self.assertEqual(self.call(shell, 154, worker.pid, worker.pid), 0)
        self.put(shell, struct.pack("<i", worker.pid))
        self.assertEqual(self.call(shell, 29, self.TTY, abi.TIOCSPGRP, SCRATCH), 0)
        return worker

    def foreground(self, shell):
        self.world.terminal = shell.console or self.world.terminal
        self.assertEqual(self.call(shell, 29, self.TTY, abi.TIOCGPGRP, SCRATCH + 64), 0)
        return struct.unpack("<i", shell.mem.read(SCRATCH + 64, 4))[0]

    def test_ctrl_c_ends_the_foreground_job_of_the_console_that_sent_it(self):
        first, first_client, first_shell = self.attach()
        second, _, second_shell = self.attach()
        job = self.job(first_shell)
        other = self.job(second_shell)
        # Each console is its own session. Neither moves the local terminal's group.
        self.assertEqual((first.foreground, second.foreground, self.world.foreground),
                         (job.pid, other.pid, 1))
        self.assertEqual((self.foreground(first_shell), self.foreground(second_shell)), (job.pid, other.pid))

        first_client.send(b"i\x03")
        write, written = os.write, []
        with patch("os.write", lambda fd, data: written.append(fd) or write(fd, data)):
            self.assertTrue(first.pump(self.world))
        self.assertEqual(sorted(self.world.tasks), [1, first_shell.pid, second_shell.pid, other.pid])
        self.assertEqual(first_shell.children, {job.pid: (job.pid, abi.SIGINT)})
        # The mark travels through this console's PTY, not the supervisor's stdout.
        self.assertEqual(written, [first.tty.output])
        self.assertEqual(os.read(first.tty.master, 64), b"^C\r\n")
        # The shell reaps the job and takes the terminal back, as ash does.
        self.assertEqual(self.call(first_shell, 260, -1, SCRATCH, 0), job.pid)
        self.assertEqual(struct.unpack("<I", first_shell.mem.read(SCRATCH, 4))[0], abi.SIGINT)
        self.put(first_shell, struct.pack("<i", first_shell.pid))
        self.world.terminal = first
        self.assertEqual(self.call(first_shell, 29, self.TTY, abi.TIOCSPGRP, SCRATCH), 0)

        # With the shell in front, Ctrl-C clears its input line and ends nothing.
        first_client.send(b"i\x03")
        self.assertTrue(first.pump(self.world))
        self.assertEqual(sorted(self.world.tasks), [1, first_shell.pid, second_shell.pid, other.pid])
        self.assertEqual(os.read(first.tty.input, 8), b"\x15\r")

    def test_foreground_group_requests_are_range_checked(self):
        console, _, shell = self.attach()
        self.world.terminal = console
        for group, error in ((-1, abi.EINVAL), (0, abi.ESRCH)):
            self.put(shell, struct.pack("<i", group))
            self.assertEqual(self.call(shell, 29, self.TTY, abi.TIOCSPGRP, SCRATCH), -error)
        self.assertEqual(self.call(shell, 29, self.TTY, abi.TIOCSPGRP, 0), -abi.EFAULT)
        self.assertEqual(self.call(shell, 29, self.TTY, (1 << 32) | abi.TIOCGPGRP, SCRATCH), 0)
        self.assertEqual(console.foreground, shell.pid)

    def test_the_local_terminal_keeps_its_own_foreground_group(self):
        self.world.terminal = types.SimpleNamespace(interactive=True)
        job = self.job(self.shell)
        self.assertEqual((self.world.foreground, self.foreground(self.shell)), (job.pid, job.pid))


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists() and RELAY.exists() and shutil.which("qemu-system-riscv64")
                     and (ROOT / "build/cache/busybox-riscv64").exists(),
                     "build and launch the Unix world once to cache its userland")
class UnixBootTests(unittest.TestCase):
    def guest(self, command, harts=3):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "session"
            result = subprocess.run(
                [str(ROOT / "positron"), "world", "unix", "--workdir", str(work),
                 "--harts", str(harts), "--command", command],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=35,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((work / "session.json").read_text())
            self.assertFalse(report["transcript_errors"])
            return result.stdout, report

    def test_pipeline_open_description_and_wait(self):
        command = """
            set -e
            mkdir lab && cd lab
            seq 1 20000 | sort -nr > data
            exec 4<data
            mv data moved && rm moved
            sha256sum <&4 | cut -d' ' -f1
            name=$(pwd)
            (cd /; echo "$name")
            sleep 0.02 & wait
            echo done
        """
        data = "".join(f"{i}\n" for i in range(20000, 0, -1))
        for harts in (1, 3):
            with self.subTest(harts=harts):
                output, report = self.guest(command, harts)
                self.assertEqual(output, hashlib.sha256(data.encode()).hexdigest()
                                 + "\n/home/guest/lab\ndone\n")
                self.assertGreater(report["file_spills"], 0)
                self.assertGreater(report["forks"], 2)
                if harts == 1:
                    self.assertEqual(report["migrations"], 0)
                else:
                    self.assertGreater(report["migrations"], 0)

    def test_unrepresentable_file_offsets_return_errors_and_the_session_continues(self):
        # pread64(0, sp-64, 1, 2^63) and mmap(0, 4096, PROT_READ, MAP_PRIVATE, 0, 2^63) on a regular file.
        pread = executable(addi(A0, 0, 0), addi(A1, SP, -64), addi(A2, 0, 1), addi(A3, 0, 1),
                           slli(A3, A3, 63), addi(A7, 0, 67), ECALL, *leave())
        mapped = executable(addi(A0, 0, 0), addi(A1, 0, 1), slli(A1, A1, 12), addi(A2, 0, 1),
                            addi(A3, 0, 2), addi(A4, 0, 0), addi(A5, 0, 1), slli(A5, A5, 63),
                            addi(A7, 0, 222), ECALL, *leave())
        output, report = self.guest(
            guest_file(pread, "pread") + "; " + guest_file(mapped, "mapped") + "; echo data > f\n"
            "./pread < f; echo $?; ./mapped < f; echo $?; cat f; (echo still | cat)")
        self.assertEqual(output, f"{-abi.EINVAL & 255}\n{-abi.EOVERFLOW & 255}\ndata\nstill\n")
        self.assertEqual(report["provider_faults"], {})
        self.assertEqual((report["syscalls"]["67"], report["exit_status"]), (1, 0))

    def test_full_volume_keeps_fork_exec_and_the_process_table_whole(self):
        command = """
            for n in 1 2 3 4 5; do dd if=/dev/zero of=fill$n bs=1M count=32 2>/dev/null; done
            dd if=/dev/zero of=pad bs=4k 2>/dev/null; dd if=/dev/zero of=last bs=1 2>/dev/null
            df -k . | tail -1 | tr -s ' ' | cut -d' ' -f4
            dd if=/dev/zero of=extra bs=64k count=1 2>/dev/null || echo refused
            echo left | cat
            (echo sub; exit 3); echo $?
            ls /proc | grep -c '^[0-9]'
            rm fill1; echo room > extra && cat extra
        """
        output, report = self.guest(command)
        self.assertEqual(output, "0\nrefused\nleft\nsub\n3\n3\nroom\n")
        self.assertEqual(report["provider_faults"], {})

    def test_independently_created_guest_executable(self):
        # li a0,42 / li a7,93 / ecall. The user creates the ELF in the guest.
        program = struct.pack("<III", 0x02a00513, 0x05d00893, 0x73)
        elf = make_elf([{"paddr": 0x40000, "data": program}], entry=0x40000)
        escaped = "".join(f"\\{byte:03o}" for byte in elf)
        output, _ = self.guest(f"printf '{escaped}' > program; chmod +x program; ./program; echo $?")
        self.assertEqual(output, "42\n")

    def test_live_provider_trial_preserves_an_open_description(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "session"
            plugin = ROOT / "worlds/unix/bulk.py"
            argv = [str(ROOT / "positron"), "world", "unix", "--workdir", str(work),
                    "--allow-provider", str(plugin)]
            with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True) as client:
                def shell(command):
                    print(command, file=client.stdin, flush=True)
                    self.assertTrue(select.select([client.stdout], [], [], 10)[0])
                    return client.stdout.readline()

                try:
                    expected = shell("echo persistent > f; exec 4<f; cat f")
                    self.assertEqual(expected, "persistent\n")
                    before = send(work, ["status"])
                    candidate = propose(before)
                    self.assertEqual(candidate, hashlib.sha256(plugin.read_bytes()).hexdigest())
                    trial = send(work, ["try", "0", candidate, "30"])
                    self.assertEqual(trial["revision"], 1)
                    self.assertEqual(shell("rm f; cat <&4"), expected)
                    observed = send(work, ["status"])
                    self.assertEqual(observed["provider_counts"]["sendfile_bytes"], len(expected))
                    self.assertIsNone(propose(observed))
                    self.assertIn("error", send(work, ["keep", "0"]))
                    self.assertEqual(send(work, ["keep", "1"])["active"], candidate)
                    self.assertEqual(send(work, ["try", "2", "initial", "1"])["revision"], 3)
                    time.sleep(1.1)
                    self.assertEqual(send(work, ["status"])["active"], candidate)
                finally:
                    client.stdin.close()
                    client.wait(timeout=10)
            self.assertEqual(client.returncode, 0)
            report = json.loads((work / "session.json").read_text())
            self.assertEqual([c["action"] for c in report["changes"]], ["try", "keep", "try", "expired"])

    @contextmanager
    def evolving(self, *options):
        with tempfile.TemporaryDirectory() as tmp:
            self.work = Path(tmp) / "world"
            command = [str(ROOT / "positron"), "world", "unix", "--workdir", str(self.work),
                       "--evolve", "--guards", str(ROOT / "worlds/unix/guards.json"), *options]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  bufsize=0) as self.client:
                try:
                    self.assertEqual(self.line("echo ready"), "ready")
                    yield
                finally:
                    self.client.stdin.close()
                    self.client.wait(timeout=15)
            self.assertEqual(self.client.returncode, 0)
            self.report = json.loads((self.work / "session.json").read_text())
            self.transcript = (self.work / "transcript.jsonl").read_text()
            self.assertFalse(self.report["transcript_errors"])

    def line(self, command=None):
        if command:
            self.client.stdin.write((command + "\n").encode())
        self.assertTrue(select.select([self.client.stdout], [], [], 10)[0])
        return self.client.stdout.readline().decode().rstrip("\n")

    def control(self, *args):
        result = send(self.work, list(map(str, args)))
        self.assertNotIn("error", result)
        return result

    def held(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            held = self.control("status")["evolution"]["held"]
            if held:
                return held
        self.fail("controller did not see a request")

    def test_one_shot_other_tasks_guard_and_deadline(self):
        with self.evolving():
            self.control("watch", 0, 160, 5000)
            self.assertEqual(self.line("(sleep 0.1; echo concurrent) & uname -r; wait"), "concurrent")
            held = self.held()
            self.assertEqual(held["request"][0], 160)
            answer = ["answer", "0", held["id"], "0", "0"]
            self.assertIn("error", send(self.work, [*answer, "00"]))
            data = bytearray(390)
            data[:5], data[130:134], data[260:267] = b"Linux", b"once", b"riscv64"
            self.control(*answer, data.hex())
            self.assertEqual(self.line(), "once")
            self.assertIn("error", send(self.work, [*answer, data.hex()]))
            self.assertEqual(self.line("uname -r"), "6.0-positron")

            self.control("watch", 0, 160, 350)
            self.client.stdin.write(b"uname -r\n")
            late = self.held()["id"]
            self.assertEqual(self.line(), "6.0-positron")
            self.assertIn("error", send(self.work, ["answer", "0", late, "0"]))
            events = self.control("status")["evolution"]["outcomes"]
            self.assertEqual([e["outcome"] for e in events], ["answered", "missed deadline"])
            self.assertGreaterEqual(events[-1]["elapsed_us"], 350000)

    def test_answer_to_a_bad_destination_is_recorded_as_chosen_and_undelivered(self):
        with self.evolving():
            # uname(NULL), then exit with its result. Only the guest knows the pointer is bad.
            client = executable(addi(A0, 0, 0), addi(A7, 0, 160), ECALL, *leave())
            self.assertEqual(self.line(guest_file(client) + "; echo made"), "made")
            data = bytearray(390)
            data[:5], data[130:134], data[260:267] = b"Linux", b"once", b"riscv64"
            for command, result, outcome in (("./client; echo $?", -errno.EFAULT & 255, "delivery failed"),
                                             ("uname -r", "once", "answered")):
                self.control("watch", 0, 160, 5000)
                self.client.stdin.write((command + "\n").encode())
                held = self.held()
                self.control("answer", 0, held["id"], 0, 0, data.hex())
                self.assertEqual(self.line(), str(result))
                event = self.control("status")["evolution"]["outcomes"][-1]
                self.assertEqual((event["id"], event["outcome"]), (held["id"], outcome))
                self.assertEqual(event["chosen"], dict(value=0, index=0, size=390,
                                                       sha256=hashlib.sha256(data).hexdigest()))
                delivered = (dict(value=0, errno=None, copied=390) if outcome == "answered"
                             else dict(value=-abi.EFAULT, errno="EFAULT", copied=0))
                self.assertEqual(event["delivered"], delivered)
                self.assertIsNone(self.control("status")["evolution"]["held"])
            self.assertEqual(self.line("uname -r"), "6.0-positron")
        notes = [json.loads(line)["args"] for line in self.transcript.splitlines()
                 if "controller reply" in line]
        self.assertEqual([(n["text"], n.get("outcome")) for n in notes],
                         [("controller reply chosen", None), ("controller reply", "delivery failed"),
                          ("controller reply chosen", None), ("controller reply", "answered")])
        self.assertNotIn(bytes(data).hex()[:64], self.transcript)

    @unittest.skipUnless(shutil.which("rustc"), "needs the project's RV64 compiler")
    def test_live_postboot_provider_replaces_placement_adds_cpu_and_survives_failure(self):
        with self.evolving():
            # Independent guest client. Exit with getcpu(&cpu, NULL, NULL) or errno.
            client = executable(0xff810513, 0x593, 0x613, 0x0a800893, 0x73, 0x51463,
                                0xff816503, 0x05d00893, 0x73)
            self.assertEqual(self.line(guest_file(client) + "; ./client; echo $?"),
                             str(-errno.ENOSYS & 255))
            self.assertEqual(self.line("echo saved > x; exec 3<x; rm x; uname -r"), "6.0-positron")
            self.assertIn("168", self.control("status")["unsupported"])
            image = self.work / "new.elf"
            subprocess.run(["rustc", "--target", "riscv64imac-unknown-none-elf", "--edition", "2021",
                            "-C", "opt-level=s", "-C", "panic=abort", "-C", "strip=symbols",
                            "worlds/unix/identity.rs", "-o", str(image)], cwd=ROOT, check=True)
            binary = image.read_bytes()
            candidate = stage(self.work, 0, "160,168,place", binary)["staged"]
            preview = self.control("test", 0, candidate, 160)
            self.assertEqual(bytes.fromhex(preview["hex"])[130:138], b"6.8-lab\0")
            self.assertEqual(self.line("uname -r"), "6.0-positron")
            self.control("try", 0, candidate, 60)
            self.assertEqual(self.line("uname -r"), "6.8-lab")
            self.assertEqual(self.line("./client; echo $?"), "1")
            self.control("keep", 1)
            self.assertGreater(self.control("status")["provider_counts"]["rv64_place"], 0)

            # A plausible, structurally valid reply violates the owner's invariant.
            bad = binary.replace(b"riscv64", b"unknown")
            self.assertNotEqual(bad, binary)
            self.assertIn("error", stage(self.work, 1, "160", bad))
            changed = stage(self.work, 2, "160", bad)["staged"]
            self.assertIn("error", send(self.work, ["test", "2", changed, "160"]))
            self.control("try", 2, changed, 10)
            self.assertEqual(self.line("uname -m"), "riscv64")
            after = self.control("status")
            self.assertEqual(after["active"], candidate)
            self.assertIn("guard", after["evolution"]["last_failure"]["outcome"])

            loop = stage(self.work, 4, "160", executable(0x6f))["staged"]
            self.control("try", 4, loop, 10)
            self.control("keep", 5)
            self.assertEqual(self.line("uname -r"), "6.8-lab")
            self.assertEqual(self.line("cat <&3"), "saved")
            state = self.control("status")
            self.assertEqual(state["active"], candidate)
            self.assertEqual(state["evolution"]["last_failure"]["outcome"], "timeout")
        self.assertEqual([c["action"] for c in self.report["changes"]],
                         ["try", "keep", "try", "fault", "try", "keep", "fault"])

    def test_same_address_reloads_and_faults_are_contained(self):
        with self.evolving():
            for number in (5, 9, None, 23):
                code = (executable(number << 20 | 0x513, 0x593, 0x613, 0x73) if number
                        else executable(0x00100073))
                candidate = stage(self.work, 0, "456", code)["staged"]
                result = send(self.work, ["test", "0", candidate, "456"])
                if number:
                    self.assertEqual(result["result"], number)
                else:
                    self.assertEqual(result["error"], "trap 3")
            # A syscall result trying to copy 4097 bytes cannot reach the task.
            large = executable(0x15b7, 0x00158593, 0x613, 0x73)
            bad = stage(self.work, 0, "160", large)["staged"]
            self.control("try", 0, bad, 10)
            self.assertEqual(self.line("uname -m"), "riscv64")
            self.assertEqual(self.control("status")["active"], "initial")
            impossible = stage(self.work, 2, "place", executable(0x513, 0x593, 0x613, 0x73))["staged"]
            self.control("try", 2, impossible, 10)
            self.assertEqual(self.line("echo progress"), "progress")
            self.assertEqual(self.control("status")["active"], "initial")

    def test_controller_defined_request_reads_caller_bytes(self):
        with self.evolving():
            # The new call returns a byte from the pointer in argument zero.
            # Its caller supplies a value unknown to the installed program.
            nr = 456
            reader = executable(0x513, 0x100593, 0x700613, 0x73,  # request one input byte
                                0x54503, 0x593, 0x613, 0x73)    # lbu a0,0(a0) and reply
            digest = stage(self.work, 0, str(nr), reader)["staged"]
            self.control("try", 0, digest, 30)
            for value in (79, 201):
                guest = executable(0xff810513, value << 20 | 0x593, 0x00b50023,
                                   nr << 20 | 0x893, 0x73, 0x05d00893, 0x73)
                self.assertEqual(self.line(guest_file(guest) + "; ./client; echo $?"), str(value))
            self.control("revert", 1)
            self.assertEqual(self.line("./client; echo $?"), str(-errno.ENOSYS & 255))

    def test_external_worker_uses_telemetry_and_supplies_code(self):
        with self.evolving():
            client = executable(0x1c800893, 0x73, 0x05d00893, 0x73)
            self.assertEqual(self.line(guest_file(client) + "; ./client; echo $?"),
                             str(-errno.ENOSYS & 255))
            events = []

            def decide(observation):
                world = observation["world"]
                self.assertNotIn("recent", world)
                if not observation["history"]:
                    self.assertIn("456", world["unsupported"])
                    op, args = "stage", ["456", "1305a002930500001306000073000000"]
                elif len(observation["history"]) == 1:
                    staged = observation["history"][-1]["response"]["staged"]
                    op, args = "test", [staged, "456"]
                else:
                    self.assertEqual(observation["history"][-1]["response"]["result"], 42)
                    op, args = "try", [next(iter(world["programs"])), "10"]
                return {"action": op, "args": args, "prediction": "guest receives 42"}

            unix_worker.run(self.work, "Extend the missing operation.", 3, decide, events.append)
            self.assertEqual(self.line("./client; echo $?"), "42")
            self.assertEqual(len(events), 6)
            self.assertIn("decision_us", events[-1])

    def fulfillment(self, *args):
        return request(self.work, *args)

    def pending(self, expected):
        scene = wait(self.work, 3)
        self.assertIn("pending", scene)
        req, = scene["pending"]
        self.assertEqual(req["kind"], expected, scene)
        return req

    def supply(self, token, kind, path, content, op="supply"):
        return self.fulfillment(op, token, kind, path, base64.b64encode(content).decode())

    def test_unannounced_command_and_deferred_followup(self):
        with self.evolving("--policy", "optimistic", "--patience", "5"):
            name = "trial" + secrets.token_hex(4)
            line = f"echo hit >> hits; echo left | {name} 'two words' | cat"
            self.client.stdin.write((line + "\n").encode())
            req = self.pending("lookup")
            self.assertEqual(req["path"], "/usr/bin/" + name)
            self.assertIn(line, self.fulfillment("scene")["lines"])
            self.assertNotIn(name, json.dumps(self.control("status")))
            self.assertNotIn(name, json.dumps(unix_worker.observe(self.work)))
            self.fulfillment("promise", req["id"], "/home/guest/later")
            script = b'#!/bin/sh\nread v\necho "$v: $1"\ncat later\n'
            self.supply(req["id"], "program", req["path"], script)
            self.assertEqual(self.line(), "left: two words")
            follow = self.pending("promised")
            self.assertNotEqual(req["id"], follow["id"])
            self.assertEqual(follow["cwd"], "/home/guest")
            self.supply(follow["id"], "file", follow["path"], b"second\n")
            self.assertEqual(self.line(), "second")
            self.assertEqual(self.line("wc -l < hits").strip(), "1")
            self.assertEqual(self.line(f"echo right | {name} changed"), "right: changed")
            self.assertEqual(self.line(), "second")
            self.assertEqual(self.line("cat later"), "second")
        self.assertEqual(self.report["fulfillment"]["counts"]["supplied"], 2)
        self.assertEqual(self.report["fulfillment"]["outstanding"], 0)
        self.assertNotIn(name, json.dumps(self.report))

    def test_review_existing_input_and_protect_user_files(self):
        with self.evolving("--policy", "optimistic", "--patience", "5"):
            self.assertEqual(self.line("echo original > file; echo ok"), "ok")
            self.fulfillment("arm")
            self.client.stdin.write(b"echo once >> file; cat file\n")
            req = self.pending("input")
            self.assertEqual(base64.b64decode(self.fulfillment("read", "/home/guest/file")["data"]),
                             b"original\n")
            with self.assertRaisesRegex(ValueError, "occupied"):
                self.supply(req["id"], "file", "/home/guest/file", b"overwritten")
            self.fulfillment("resume", req["id"])
            self.assertEqual(self.line(), "original")
            self.assertEqual(self.line(), "once")
            self.assertEqual(self.line("wc -l <file").strip(), "2")
            self.assertFalse(self.fulfillment("scene")["armed"])
            with self.assertRaisesRegex(ValueError, "stale"):
                self.supply(req["id"], "file", "/home/guest/new", b"late")

    def test_followup_with_expanded_arguments_and_expiry(self):
        with self.evolving("--policy", "optimistic", "--patience", "0.8"):
            name = "view_" + secrets.token_hex(4)
            self.client.stdin.write(f"(cd /proc && cat {name})\n".encode())
            first = self.pending("virtual")
            self.assertEqual(first["path"], "/proc/" + name)
            self.supply(first["id"], "file", first["path"], b"observed\n")
            self.assertEqual(self.line(), "observed")
            self.client.stdin.write(b"arg='p q'; /tmp/absent \"$arg\" 2>/dev/null; echo $?\n")
            req = self.pending("exec")
            self.assertEqual(req["argv"], ["/tmp/absent", "p q"])
            self.assertEqual(self.line(), "127")
            with self.assertRaisesRegex(ValueError, "stale"):
                self.supply(req["id"], "program", req["path"], b"#!/bin/sh\nexit 0\n")
            self.assertEqual(self.line("test ! -e /tmp/absent && echo clean"), "clean")
        self.assertEqual(self.report["fulfillment"]["counts"]["expired"], 1)

    def test_unanticipated_syscall_can_be_answered_without_replay(self):
        with self.evolving("--policy", "optimistic", "--patience", "5"):
            nr = 1024 + secrets.randbelow(1024)
            client = executable(nr << 20 | 0x893, 0x73, 0x05d00893, 0x73)
            self.client.stdin.write((guest_file(client) + "; ./client; echo $?\n").encode())
            req = self.pending("syscall")
            self.assertEqual(req["nr"], nr)
            self.fulfillment("answer", req["id"], "73")
            self.assertEqual(self.line(), "73")
            self.assertEqual(self.control("status")["syscalls"][str(nr)], 1)

    def test_no_observation_endpoint_under_ordinary_evolution(self):
        with self.evolving():
            with self.assertRaises(ValueError):
                self.fulfillment("scene")
            self.assertEqual(self.line("this_should_be_missing 2>/dev/null; echo $?"), "127")

    def test_optimistic_login_replacement_and_interrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.work = Path(tmp) / "world"
            command = [str(ROOT / "positron"), "world", "unix", "--workdir", str(self.work),
                       "--policy", "optimistic", "--patience", "5"]
            master, slave = os.openpty()
            termios.tcsetwinsize(slave, (30, 120))

            def until(marker):
                data = bytearray()
                deadline = time.monotonic() + 10
                while marker not in data:
                    self.assertTrue(select.select([master], [], [], max(0, deadline - time.monotonic()))[0],
                                    bytes(data))
                    data.extend(os.read(master, 4096))
                return bytes(data).replace(b"\r", b"")

            try:
                with subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave) as console:
                    try:
                        until(b"login: ")
                        user = b"local_" + secrets.token_hex(3).encode()
                        os.write(master, b"../invalid\n")
                        until(b"login: ")
                        os.write(master, user + b"\n")
                        prompt = user + b"@positron:~$ "
                        until(prompt)
                        os.write(master, b"whoami; pwd; echo $USER $LOGNAME $HOME; id -gn\r")
                        home = b"/home/" + user
                        self.assertIn(b"\n".join([user, home, b" ".join([user, user, home]), user]),
                                      until(prompt))
                        self.fulfillment("arm")
                        os.write(master, b"uname -r; /bin/uname -r; type pwd\r")
                        req = self.pending("input")
                        self.supply(req["id"], "replace", "/bin/uname",
                                    b'#!/bin/sh\necho "version $1"\n')
                        observed = until(prompt)
                        self.assertIn(b"version -r\nversion -r\npwd is a shell builtin", observed)
                        self.fulfillment("arm")
                        os.write(master, b"echo wrong > effect\r")
                        cancelled = self.pending("input")
                        os.write(master, b"\x03")
                        until(prompt)
                        self.assertNotIn("effect", self.fulfillment("read", home.decode())["entries"])
                        with self.assertRaisesRegex(ValueError, "stale"):
                            self.fulfillment("resume", cancelled["id"])
                        os.write(master, b"exit\r")
                        self.assertEqual(console.wait(timeout=10), 0)
                    finally:
                        if console.poll() is None:
                            os.write(master, b"\x1d")
                            console.wait(timeout=15)
            finally:
                os.close(slave)
                os.close(master)


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(GATE.exists() and RELAY.exists() and shutil.which("qemu-system-riscv64")
                     and (ROOT / "build/cache/busybox-riscv64").exists(),
                     "build and launch the Unix world once to cache its userland")
class InterruptTests(unittest.TestCase):
    """Ctrl-C from a real terminal, on the local console and on an attached one."""
    JOB = b"sh -c 'echo started; sleep 100'\r"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name) / "world"
        self.master, slave = os.openpty()
        self.addCleanup(os.close, self.master)
        termios.tcsetwinsize(slave, (30, 120))
        self.slave = slave
        self.addCleanup(os.close, slave)

    def start(self, *args, **streams):
        # Its own process group, so a failed test can take the emulator down with it.
        process = subprocess.Popen([sys.executable, "-m", "harness.worlds.unix", *args], cwd=ROOT,
                                   start_new_session=True, **streams)
        self.addCleanup(self.reap, process)
        return process

    @staticmethod
    def reap(process):
        if process.poll() is None:
            # The leader is alive, so this group is still the one start() created.
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
        for stream in (process.stdout, process.stderr):
            if stream:
                stream.close()

    def until(self, marker, seconds=10):
        data = bytearray()
        deadline = time.monotonic() + seconds
        while marker not in data:
            if not select.select([self.master], [], [], max(0, deadline - time.monotonic()))[0]:
                self.fail(f"no {marker!r} within {seconds} s after {bytes(data)!r}")
            data.extend(os.read(self.master, 4096).replace(b"\r", b""))
        return bytes(data)

    def interrupt_foreground_job(self, prompt):
        self.until(prompt)
        os.write(self.master, self.JOB)
        self.until(b"started\n")
        started = time.monotonic()
        os.write(self.master, b"\x03")
        shown = self.until(prompt, 5)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn(b"^C", shown)
        # Count with the shell's own glob, so the count starts no process.
        os.write(self.master, b"s=$?; set -- /proc/[0-9]*; echo status=$s tasks=$#\r")
        return self.until(prompt)

    def test_local_console_interrupts_the_foreground_job(self):
        console = self.start("--workdir", str(self.work), stdin=self.slave, stdout=self.slave,
                             stderr=self.slave)
        self.until(b"login: ")
        os.write(self.master, b"guest\n")
        self.assertIn(b"status=130 tasks=1\n", self.interrupt_foreground_job(b"guest@positron:~$ "))
        os.write(self.master, b"exit\r")
        self.assertEqual(console.wait(timeout=10), 0)

    def test_attached_console_interrupts_only_its_own_foreground_job(self):
        supervisor = self.start("--contract", str(ROOT / "contracts/owner-access.json"),
                                "--workdir", str(self.work), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertIn("ready", supervisor.stdout.readline())
        other = self.start("--attach", str(self.work), "--command", "echo other; sleep 30; echo survived",
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           text=True)
        self.assertEqual(other.stdout.readline(), "other\n")
        console = self.start("--attach", str(self.work), stdin=self.slave, stdout=self.slave,
                             stderr=self.slave)
        # This shell remains, with the other console's shell and its sleep.
        self.assertIn(b"status=130 tasks=3\n", self.interrupt_foreground_job(b"guest@positron:~$ "))
        self.assertIsNone(other.poll())
        os.write(self.master, b"exit\r")
        self.assertEqual(console.wait(timeout=10), 0)
        self.reap(other)
        stop = subprocess.run([sys.executable, "-m", "harness.worlds.unix", "--stop", str(self.work)],
                              cwd=ROOT, capture_output=True, timeout=20)
        self.assertEqual(stop.returncode, 0, stop.stderr)
        supervisor.wait(timeout=20)
        # The interrupt mark went to the console, never to the supervisor's own output.
        self.assertNotIn("^C", supervisor.stdout.read() + supervisor.stderr.read())
