"""RV64 Linux guest ABI numbers. The provider never borrows the host's.

RISC-V uses the generic Linux tables (asm-generic). Session state such as
open flags is kept in these guest numbers. Host numbers appear in two
places only. A Python OSError carries a host errno, which `guest_errno`
translates when a call returns. Terminal ioctls reach a host PTY through
`HOST_IOCTL`.
"""
from __future__ import annotations

import errno
import termios

# asm-generic/errno-base.h and errno.h
ERRNO = {
    "EPERM": 1, "ENOENT": 2, "ESRCH": 3, "EINTR": 4, "EIO": 5, "ENXIO": 6, "E2BIG": 7,
    "ENOEXEC": 8, "EBADF": 9, "ECHILD": 10, "EAGAIN": 11, "ENOMEM": 12, "EACCES": 13,
    "EFAULT": 14, "ENOTBLK": 15, "EBUSY": 16, "EEXIST": 17, "EXDEV": 18, "ENODEV": 19,
    "ENOTDIR": 20, "EISDIR": 21, "EINVAL": 22, "ENFILE": 23, "EMFILE": 24, "ENOTTY": 25,
    "ETXTBSY": 26, "EFBIG": 27, "ENOSPC": 28, "ESPIPE": 29, "EROFS": 30, "EMLINK": 31,
    "EPIPE": 32, "EDOM": 33, "ERANGE": 34, "EDEADLK": 35, "ENAMETOOLONG": 36, "ENOLCK": 37,
    "ENOSYS": 38, "ENOTEMPTY": 39, "ELOOP": 40, "ENOMSG": 42, "EIDRM": 43, "ECHRNG": 44,
    "EL2NSYNC": 45, "EL3HLT": 46, "EL3RST": 47, "ELNRNG": 48, "EUNATCH": 49, "ENOCSI": 50,
    "EL2HLT": 51, "EBADE": 52, "EBADR": 53, "EXFULL": 54, "ENOANO": 55, "EBADRQC": 56,
    "EBADSLT": 57, "EBFONT": 59, "ENOSTR": 60, "ENODATA": 61, "ETIME": 62, "ENOSR": 63,
    "ENONET": 64, "ENOPKG": 65, "EREMOTE": 66, "ENOLINK": 67, "EADV": 68, "ESRMNT": 69,
    "ECOMM": 70, "EPROTO": 71, "EMULTIHOP": 72, "EDOTDOT": 73, "EBADMSG": 74,
    "EOVERFLOW": 75, "ENOTUNIQ": 76, "EBADFD": 77, "EREMCHG": 78, "ELIBACC": 79,
    "ELIBBAD": 80, "ELIBSCN": 81, "ELIBMAX": 82, "ELIBEXEC": 83, "EILSEQ": 84,
    "ERESTART": 85, "ESTRPIPE": 86, "EUSERS": 87, "ENOTSOCK": 88, "EDESTADDRREQ": 89,
    "EMSGSIZE": 90, "EPROTOTYPE": 91, "ENOPROTOOPT": 92, "EPROTONOSUPPORT": 93,
    "ESOCKTNOSUPPORT": 94, "EOPNOTSUPP": 95, "EPFNOSUPPORT": 96, "EAFNOSUPPORT": 97,
    "EADDRINUSE": 98, "EADDRNOTAVAIL": 99, "ENETDOWN": 100, "ENETUNREACH": 101,
    "ENETRESET": 102, "ECONNABORTED": 103, "ECONNRESET": 104, "ENOBUFS": 105,
    "EISCONN": 106, "ENOTCONN": 107, "ESHUTDOWN": 108, "ETOOMANYREFS": 109,
    "ETIMEDOUT": 110, "ECONNREFUSED": 111, "EHOSTDOWN": 112, "EHOSTUNREACH": 113,
    "EALREADY": 114, "EINPROGRESS": 115, "ESTALE": 116, "EUCLEAN": 117, "ENOTNAM": 118,
    "ENAVAIL": 119, "EISNAM": 120, "EREMOTEIO": 121, "EDQUOT": 122, "ENOMEDIUM": 123,
    "EMEDIUMTYPE": 124, "ECANCELED": 125, "ENOKEY": 126, "EKEYEXPIRED": 127,
    "EKEYREVOKED": 128, "EKEYREJECTED": 129, "EOWNERDEAD": 130, "ENOTRECOVERABLE": 131,
    "ERFKILL": 132, "EHWPOISON": 133,
}
# Host spellings of a generic number that Python may report first.
ALIASES = {"EWOULDBLOCK": "EAGAIN", "EDEADLOCK": "EDEADLK", "ENOTSUP": "EOPNOTSUPP"}
ERRNO_NAMES = {number: name for name, number in ERRNO.items()}

# asm-generic/fcntl.h, octal as in the header
OPEN = {
    "O_RDONLY": 0o0, "O_WRONLY": 0o1, "O_RDWR": 0o2, "O_ACCMODE": 0o3, "O_CREAT": 0o100,
    "O_EXCL": 0o200, "O_NOCTTY": 0o400, "O_TRUNC": 0o1000, "O_APPEND": 0o2000,
    "O_NONBLOCK": 0o4000, "O_DSYNC": 0o10000, "O_DIRECT": 0o40000, "O_LARGEFILE": 0o100000,
    "O_DIRECTORY": 0o200000, "O_NOFOLLOW": 0o400000, "O_NOATIME": 0o1000000,
    "O_CLOEXEC": 0o2000000, "O_PATH": 0o10000000,
}
FCNTL = {"F_DUPFD": 0, "F_GETFD": 1, "F_SETFD": 2, "F_GETFL": 3, "F_SETFL": 4,
         "F_DUPFD_CLOEXEC": 1030, "FD_CLOEXEC": 1}
# linux/fcntl.h. AT_FDCWD is a signed int.
AT = {"AT_FDCWD": -100, "AT_SYMLINK_NOFOLLOW": 0x100, "AT_REMOVEDIR": 0x200,
      "AT_SYMLINK_FOLLOW": 0x400, "AT_EMPTY_PATH": 0x1000}
# asm-generic/poll.h
POLL = {"POLLIN": 0x1, "POLLPRI": 0x2, "POLLOUT": 0x4, "POLLERR": 0x8, "POLLHUP": 0x10,
        "POLLNVAL": 0x20}
# asm-generic/ioctls.h
IOCTL = {"TCGETS": 0x5401, "TCSETS": 0x5402, "TCSETSW": 0x5403, "TCSETSF": 0x5404,
         "TIOCGPGRP": 0x540f, "TIOCSPGRP": 0x5410, "TIOCGWINSZ": 0x5413, "FIONREAD": 0x541b}
# asm-generic/mman-common.h, linux/mman.h, linux/sched.h, linux/wait.h, linux/fs.h
MEMORY = {"PROT_EXEC": 0x4, "MAP_FIXED": 0x10, "MAP_ANONYMOUS": 0x20, "MREMAP_MAYMOVE": 1}
PROCESS = {"CLONE_THREAD": 0x10000, "WNOHANG": 1, "RENAME_NOREPLACE": 1}
# asm-generic/signal.h
SIGNAL = {"SIGINT": 2, "SIGILL": 4, "SIGKILL": 9, "SIGSEGV": 11, "SIGPIPE": 13,
          "SIGTERM": 15, "SIGCHLD": 17, "SIGSTOP": 19, "SIGRTMAX": 64}
# linux/stat.h. Python's stat module is checked against this table by the tests.
MODE = {"S_IFIFO": 0o010000, "S_IFCHR": 0o020000, "S_IFDIR": 0o040000,
        "S_IFREG": 0o100000, "S_IFLNK": 0o120000}
# asm-generic/termbits.h. The 36-byte kernel termios passes through unchanged
# only on a host that agrees with every one of these.
TERMIOS = {
    "IGNBRK": 0o1, "BRKINT": 0o2, "ICRNL": 0o400, "IXON": 0o2000, "OPOST": 0o1, "ONLCR": 0o4,
    "CSIZE": 0o60, "CS8": 0o60, "CREAD": 0o200, "ISIG": 0o1, "ICANON": 0o2, "ECHO": 0o10,
    "ECHOE": 0o20, "ECHOK": 0o40, "ECHONL": 0o100, "TOSTOP": 0o400, "IEXTEN": 0o100000,
    "VINTR": 0, "VQUIT": 1, "VERASE": 2, "VKILL": 3, "VEOF": 4, "VTIME": 5, "VMIN": 6,
    "VSTART": 8, "VSTOP": 9, "VSUSP": 10, "VEOL": 11,
}
TABLES = (ERRNO, OPEN, FCNTL, AT, POLL, IOCTL, MEMORY, PROCESS, SIGNAL, MODE)
for _table in TABLES:
    globals().update(_table)

IOV_MAX = 1024
OFFSET_MAX = (1 << 63) - 1
MASK = (1 << 64) - 1

# Terminal requests that are forwarded to a host PTY, by host number.
HOST_IOCTL = {IOCTL[name]: getattr(termios, name) for name in
              ("TCGETS", "TCSETS", "TCSETSW", "TCSETSF", "TIOCGWINSZ", "FIONREAD")
              if hasattr(termios, name)}


def host_termios_matches(host=termios):
    return all(getattr(host, name, None) == value for name, value in TERMIOS.items())


def guest_errno(code, names=None):
    """Translate a host errno, as carried by OSError, to the guest's number."""
    name = (errno.errorcode if names is None else names).get(code)
    return ERRNO.get(ALIASES.get(name, name), ERRNO["EIO"])


def s32(value):
    # Linux reads an int argument from the low half of an XLEN register.
    return (value + (1 << 31)) % (1 << 32) - (1 << 31)


def u32(value):
    return value & 0xffffffff


def s64(value):
    value &= MASK
    return value - (1 << 64) if value >> 63 else value
