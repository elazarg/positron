"""Run a trusted local relay kit, including from a read-only FAT volume."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True, help="local Wi-Fi IPv4 address")
    parser.add_argument("--key", type=Path, help="private key file instead of terminal pairing")
    parser.add_argument("--port", default=42861, type=int)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    args = parser.parse_args()
    kit = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        for line in (kit/"SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ", 1)
            rel = Path(name)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError("Invalid kit path")
            if rel.parts[0] != "runtime":
                continue
            dst = work/rel
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(kit/rel, dst)
            if sha256(dst.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Runtime file changed. {name}")
        root = work/"runtime"
        for path in (root/"lib/ld-linux-x86-64.so.2", root/"qemu-system-x86_64"):
            path.chmod(0o700)
        key = ["--key", str(args.key.resolve())] if args.key else ["--pair"]
        return subprocess.call([sys.executable, "-m", "harness.x86_relay", "--bundle", str(root),
                                "--bind", args.bind, "--accel", args.accel, "--port", str(args.port),
                                *key], cwd=root, env={k:v for k,v in os.environ.items()
                                                      if k not in ("PYTHONPATH","LD_LIBRARY_PATH","LD_PRELOAD")})


if __name__ == "__main__":
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        sys.exit(130)
