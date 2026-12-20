"""Local console for an operator participating in an Optimistic Fulfillment trial."""
import argparse
import base64
import json
from pathlib import Path
import sys
import time

from .control import send
from .terminal import Display


def request(directory, *args):
    result = send(directory, ["fulfill", *args])
    if "error" in result:
        raise ValueError(result["error"])
    return result


def wait(directory, timeout=60, after=None):
    deadline = time.monotonic() + timeout
    while True:
        try:
            scene = request(directory, "scene")
        except (FileNotFoundError, ConnectionRefusedError):
            if (directory / "session.json").exists():
                return {"closed": True}
        else:
            if (scene["pending"] if after is None else scene["serial"] != after):
                return scene
        if time.monotonic() >= deadline:
            return {"timeout": True}
        time.sleep(.05)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("action", nargs="+",
                        help="scene | wait [SERIAL] | arm | disarm | pass ID | resume ID | "
                             "answer ID RESULT [INDEX HEX] | read PATH | promise ID PATH | "
                             "put/supply ID KIND PATH < CONTENT")
    parser.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()
    op, *params = args.action
    try:
        if op == "wait":
            result = wait(args.workdir, args.seconds, int(params[0]) if params else None)
        else:
            if op in ("put", "supply") and len(params) == 3:
                data = b"" if params[1] == "dir" else sys.stdin.buffer.read(65537)
                if len(data) > 65536:
                    raise ValueError("maximum guest publication is 64 KiB")
                params.append(base64.b64encode(data).decode())
            result = request(args.workdir, op, *params)
            if op == "read" and "data" in result:
                Display().write(1, base64.b64decode(result["data"]))
                if result["size"] > 65536:
                    print("truncated to 64 KiB", file=sys.stderr)
                return
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
