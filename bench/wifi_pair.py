"""Own a group for this test session. Only ephemeral public keys cross Bluetooth."""

import asyncio
import json
import secrets
import select
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from bench import wifi_board as board
from bench import wifi_direct as direct
from bench.x86_ble import check
from tools import live_x86, touch_observer

TEMPLATE = "bc83c924f8abe0a704dcc6b538c3368ea6672127a676df6a27a0c94f4e54c04a"
MARKER = b"POSITRON-WIFI-PAIR-X25519-V1".ljust(56, b"\0")


def derive(private, remote, name):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    public = private.public_key().public_bytes_raw()
    shared = private.exchange(X25519PublicKey.from_public_bytes(remote))
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"POSITRON Wi-Fi group v1" + name + public + remote,
    ).derive(shared)


def bind(raw, offer):
    header = live_x86.HEADER
    body = raw[header.size :]
    check(
        sha256(raw[: header.size]).hexdigest() == TEMPLATE
        and sha256(body).digest() == header.unpack_from(raw)[-1]
        and body.count(MARKER) == 1
        and len(offer) == len(MARKER),
        "Unexpected pairing template",
    )
    body = body.replace(MARKER, offer)
    return header.pack(*header.unpack_from(raw)[:-1], sha256(body).digest()) + body


def program(tmp, prior):
    src = Path(__file__)
    return board.template(
        tmp,
        src.with_suffix(".c"),
        61,
        TEMPLATE,
        prior=prior,
        includes=tuple(
            src.with_name(f"wifi_{i}.h") for i in ("live", "keys", "x25519", "mac")
        ),
    )


async def exchange(tmp, op, key, platform, *, forget=False):
    prior = await board.ready(op)
    check(
        prior["receiver"] in touch_observer.BOOT_RECEIVERS
        and prior["generation"] == 13,
        "Need generation 13 USB boot",
    )
    raw, meta = program(tmp, prior)
    offer = bytes(56)
    if not forget:
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

        private = X25519PrivateKey.generate()
        suffix = secrets.token_hex(4)
        name = f"DIRECT-{suffix}-POSITRON".encode()
        offer = name + private.public_key().public_bytes_raw()
    data, timing = await board.trial(
        op, board.signed(key, bind(raw, offer)), prior, page=38
    )
    check(await board.ready(op) == prior, "Dashboard changed")
    check(len(data) == 33, "Wrong enrollment reply")
    ticket = None
    if platform != "physical":
        check(data == bytes(33), "Unexpected guest pairing")
    elif forget:
        check(data == b"\x02" + bytes(32), "Key erasure unverified")
    else:
        check(data[0] == 1, "Key agreement unavailable")
        ticket = f"{suffix} {derive(private, data[1:], name).hex()}\n"
    meta["template_header_sha256"] = meta.pop("header_sha256")
    return {
        "platform": platform,
        "build": meta,
        "restored": True,
        "status": data[0],
        "retries": op.retries,
        **timing,
    }, ticket


async def run(args):
    async def trial(tmp, op, key, platform):
        nonlocal ticket
        result, ticket = await exchange(tmp, op, key, platform, forget=args.forget)
        return result

    ticket = None
    result = await board.run(args, trial)
    print(json.dumps(result), flush=True)
    return ticket


def own(ticket, *, echo=False, handbook=None, library=None, drop_first=False):
    helper = Path(__file__).resolve().with_name("wifi_direct.py")
    options = ["--echo" if echo else "--paired"]
    books = ()
    if handbook is not None or library is not None:
        books = (handbook,) if library is None else library
        check(
            len(books) == (1 if library is None else 2)
            and all(len(image) == direct.BOOK_BYTES for image in books),
            "Expected a 1 MiB archive per volume",
        )
        options = ["--handbook" if library is None else "--library"]
        if drop_first:
            options.append("--drop-first")
    with subprocess.Popen(
        [
            "pkexec",
            "--disable-internal-agent",
            "/usr/bin/python3",
            "-I",
            "-S",
            str(helper),
            *options,
        ],
        stdin=subprocess.PIPE,
    ) as owner:
        try:
            owner.stdin.write(ticket.encode("ascii"))
            for image in books:
                owner.stdin.write(image)
            owner.stdin.flush()
            while owner.poll() is None:
                if select.select([sys.stdin], [], [], 0.5)[
                    0
                ] and sys.stdin.readline().strip() in ("", "stop"):
                    break
        finally:
            owner.stdin.close()
        check(owner.wait() == 0, "Owner failed or cleanup incomplete")


def main(args):
    check(not args.echo or not args.forget, "Cannot serve while erasing")
    options = {"echo": args.echo}
    library = getattr(args, "library", False)
    handbook = getattr(args, "handbook", False)
    check(
        not getattr(args, "drop_first", False) or handbook or library,
        "Need --handbook or --library",
    )
    if handbook or library:
        check(
            args.session and not (args.echo or args.forget or (handbook and library)),
            "Need a dedicated handbook session",
        )
        if library:
            from bench import wifi_library

            images, catalog = zip(*wifi_library.catalog(), strict=True)
            record, options = {"catalog": catalog}, {"library": images}
        else:
            from bench import wifi_handbook

            image, metadata = wifi_handbook.current()
            record, options = {"archive": metadata}, {"handbook": image}
        print(json.dumps(record | {"drop_first": args.drop_first}), flush=True)
        options["drop_first"] = args.drop_first
    if args.forget or not args.session:
        asyncio.run(run(args))
        return
    check(not (direct.NET / direct.GROUP).exists(), "A group is already running")
    try:
        own(asyncio.run(run(args)), **options)
    finally:
        args.forget = True
        try:
            asyncio.run(run(args))
        except (ValueError, OSError, EOFError):
            raise SystemExit(
                "Predator key erasure unconfirmed. Reconnect and run wifi_pair --forget."
            ) from None


if __name__ == "__main__":
    parser = board.parser(__doc__)
    parser.add_argument(
        "--forget", action="store_true", help="clear the dedicated Wi-Fi session slot"
    )
    parser.add_argument(
        "--echo",
        action="store_true",
        help="also answer the paired challenge and serve the generated test object",
    )
    volumes = parser.add_mutually_exclusive_group()
    volumes.add_argument(
        "--handbook", action="store_true", help="serve the public POSITRON guides"
    )
    volumes.add_argument(
        "--library",
        action="store_true",
        help="serve the handbook and reference on one link",
    )
    parser.add_argument(
        "--drop-first",
        action="store_true",
        help="discard the first handbook receipt before delivery",
    )
    main(parser.parse_args())
