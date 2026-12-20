"""One bounded JSON question to a user-selected program.

Each invocation owns fresh pipes. Even a reply delayed past cancellation
cannot answer a second question. Callers still validate the answer against
the current observation and available operations.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import time


class AdviserError(Exception):
    """No usable answer. A failure here says nothing about the machine link."""


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise AdviserError("Adviser deadline expired")
    return left


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise AdviserError("Duplicate adviser field")
    return obj


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise AdviserError("Invalid adviser number")
    return value


def _question(process, data, deadline, limit):
    # Never wait in write() or readline(). A child may ignore stdin, return
    # just the first byte of a line or leave a pipe open after answering.
    os.set_blocking(process.stdin.fileno(), False)
    os.set_blocking(process.stdout.fileno(), False)
    pending = memoryview(data)
    while pending:
        left = _remaining(deadline)
        count = process.stdin.write(pending)
        if count:
            pending = pending[count:]
        else:
            time.sleep(min(.005, left))
    process.stdin.close()
    answer = bytearray()
    while True:
        left = _remaining(deadline)
        part = process.stdout.read(min(8192, limit + 1 - len(answer)))
        if part is None:
            time.sleep(min(.005, left))
        elif not part:
            break
        else:
            answer.extend(part)
            if len(answer) > limit:
                raise AdviserError("Adviser reply too large")
    if process.wait(timeout=_remaining(deadline)) != 0:
        raise AdviserError("Adviser exited unsuccessfully")
    if not answer.endswith(b"\n") or answer.count(b"\n") != 1:
        raise AdviserError("Expected one complete adviser line")
    obj = json.loads(answer.decode("utf-8"), object_pairs_hook=_object,
                     parse_float=_finite, parse_constant=_finite)
    if not isinstance(obj, dict):
        raise AdviserError("Expected an adviser object")
    _remaining(deadline)
    return obj


def exchange(argv, request, timeout=30, *, limit=65536):
    """Run argv once with an object on stdin and return the object on stdout.

    Each UTF-8 line, including the final LF, must fit in limit bytes. The
    deadline covers writing, reading and successful exit. Do not put command
    lines, replies or diagnostic output into exception messages or receipts.
    """
    if (not isinstance(argv, (tuple, list)) or not argv or not isinstance(request, dict)
            or type(timeout) not in (float, int) or not 0 < timeout < math.inf
            or type(limit) is not int or limit <= 0):
        raise AdviserError("Invalid adviser parameters")
    try:
        deadline = time.monotonic() + timeout
        data = json.dumps(request, allow_nan=False, separators=(",", ":")).encode() + b"\n"
        if len(data) > limit:
            raise AdviserError("Adviser question too large")
        _remaining(deadline)
        with subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
        ) as process:
            try:
                return _question(process, data, deadline, limit)
            finally:
                if process.poll() is None:
                    process.kill()
    except subprocess.TimeoutExpired:
        raise AdviserError("Adviser deadline expired") from None
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        raise AdviserError("Adviser unavailable or invalid JSON") from None
