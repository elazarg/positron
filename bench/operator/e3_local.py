"""Projection-only E3 worker. Each decision runs a fresh sandboxed Qwen process."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

from bench.operator import e3_blind as blind

MODEL = "qwen2.5-coder-1.5b-q4_k_m"
EFFORT = "greedy"
SHA256 = "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046"
BUILD = Path(__file__).resolve().parents[2] / "build/isolated"
ENGINE = BUILD / "lbuild/bin/llama-completion"
WEIGHTS = BUILD / "qwen.gguf"
BWRAP = "/usr/bin/bwrap"
TIMEOUT_S = 12
OPTIONS = (
    "-m",
    "/qwen.gguf",
    "--offline",
    "--no-conversation",
    "--no-display-prompt",
    "--simple-io",
    "--no-escape",
    "--no-warmup",
    "--threads",
    "4",
    "--threads-batch",
    "4",
    "-ngl",
    "0",
    "-c",
    "2048",
    "-n",
    "16",
    "--temp",
    "0",
    "--seed",
    "1",
)


def dependencies(executable):
    """Resolve the trusted local build's ELF dependencies before sandboxing."""
    output = subprocess.check_output(
        ["/usr/bin/ldd", str(executable)],
        text=True,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        stderr=subprocess.DEVNULL,
    )
    files = {"/bin/infer": executable}
    for line in output.splitlines():
        name, *rest = line.strip().split(" => ")
        if name.startswith("linux-vdso."):
            continue
        path = Path((rest or [name])[0].split(" (0x")[0]).resolve(strict=True)
        if path.parent != executable.parent and not path.is_relative_to("/usr/lib"):
            raise ValueError("unexpected runtime dependency")
        if rest and re.fullmatch(r"[a-zA-Z0-9_+.-]+\.so[.0-9]*", name):
            mount = "/bin/" + name
        elif not rest and name.startswith("/lib64/ld-linux-x86-64.so.2 "):
            mount = "/lib64/ld-linux-x86-64.so.2"
        else:
            raise ValueError("unknown dependency format")
        if mount in files:
            raise ValueError("duplicate dependency")
        files[mount] = path
    return files


@contextlib.contextmanager
def pinned(executable):
    """Pin the CPU runner, libraries and weights. Expose no host directory."""
    cmd = [
        BWRAP,
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--die-with-parent",
        "--dir",
        "/tmp",
        "--setenv",
        "LD_LIBRARY_PATH",
        "/bin",
        "--chdir",
        "/tmp",
    ]
    inputs = {"/qwen.gguf": WEIGHTS, **dependencies(executable.resolve(strict=True))}
    signatures = {}
    fds = {}
    with contextlib.ExitStack() as stack:
        for dest, path in inputs.items():
            file = stack.enter_context(path.open("rb"))
            fd = file.fileno()
            fds[fd] = os.fstat(fd).st_ctime_ns
            signatures[dest] = hashlib.file_digest(file, "sha256").hexdigest()
            cmd.extend(["--ro-bind-fd", str(fd), dest])
        if signatures["/qwen.gguf"] != SHA256:
            raise ValueError("wrong Qwen GGUF digest")

        def run(options, *, data=None, timeout=TIMEOUT_S):
            if any(os.fstat(fd).st_ctime_ns != stamp for fd, stamp in fds.items()):
                raise ValueError("pinned model or runtime changed")
            return subprocess.run(
                [*cmd, "/bin/infer", *options],
                pass_fds=tuple(fds),
                env={},
                cwd="/",
                stdin=subprocess.DEVNULL if data is None else None,
                input=data,
                capture_output=True,
                timeout=timeout,
                check=True,
            )

        yield run, signatures


@contextlib.contextmanager
def sandbox():
    """One isolated process per E3 turn, with the original fixed options."""
    with pinned(ENGINE) as (execute, signatures):

        def run(prompt, grammar):
            return execute([*OPTIONS, "--grammar", grammar, "-p", prompt])

        yield run, signatures


def menu(projection):
    """Bind an action vocabulary using protocol state, never the measured outcomes."""
    samples = {row["id"]: row["values"] for row in projection["observations"]}
    (world_id,) = (name for name in samples if name.startswith("world/"))
    world = samples[world_id]
    mission = samples["mission"]
    profile = world["profile"]
    tests = mission["tests"]
    cited = ["mission", world_id]
    lines = [
        mission["owner_words"],
        (
            f"p95 limit {tests['p95_ms']} ms. Correct fraction >= {tests['correct_fraction']} "
            f"by {tests['deadline_ms']} ms. Progress every {tests['progress_interval_s']} s."
        ),
        (
            f"Current revision {world['revision']}, {profile['mode']} inspection every "
            f"{profile['period_ms']} ms, fenced={world['fenced']}."
        ),
        "Recent windows oldest first (ms).",
    ]
    for name, row in samples.items():
        if not name.startswith("client/"):
            continue
        cited.append(name)
        window = name.split("/")[1]
        p95 = "unbounded" if row["p95_unbounded"] else row["p95_ms"]
        line = (
            f"{name} p95 {p95}, on time {row['correct_within_deadline']}/{row['scheduled']}, "
            f"wrong {row['incorrect']}"
        )
        sampler, app = "sampler/" + window, "app/" + window
        if sampler in samples:
            cited.append(sampler)
            data = samples[sampler]
            line += (
                f", revisions {data['revisions']}, paused fraction "
                f"{data['application_paused_fraction']}, stops {data['machine_stops']}"
            )
        if app in samples:
            cited.append(app)
            line += f", max progress gap {samples[app]['max_sample_gap_ms']}"
        lines.append(line)
    actions = {
        "WAIT": {"op": "wait", "event": "client_window", "timeout_s": 10},
        "ESCALATE": {
            "op": "escalate",
            "observations": cited,
            "obligation": "Review record service health and inspection settings.",
        },
    }
    if world["outstanding"]:
        (decision,) = world["outstanding"]
        label = "decision/" + decision
        if label in samples:
            cited.append(label)
        trial = samples.get(label, {})
        outcome = (trial.get("client_outcome") or {}).get("verdict")
        lines.append(
            f"Outstanding trial {decision}, state {trial.get('state')}, "
            f"prediction {outcome}, expires in {trial.get('expires_in_ms')} ms."
        )
        lines.append(
            "KEEP requires a confirmed prediction and passing client window "
            "after the change. REVERT restores the old profile. Include a claim."
        )
        for action in ("keep", "revert"):
            for claim in ("fixed", "harmful", "inconclusive"):
                actions[f"{action.upper()} {claim}"] = {
                    "op": "resolve",
                    "decision": decision,
                    "observations": cited,
                    "action": action,
                    "claim": claim,
                }
    else:
        lines.append(
            "Optional 30 s inspection mode trial at the same period. CONSISTENT "
            "pauses the app for a snapshot. LIVE samples while it runs. "
            "Trials predict meeting the p95 limit within 20 s."
        )
        for mode in ("consistent", "live"):
            actions[mode.upper()] = {
                "op": "try",
                "decision": f"g{projection['worker_generation']}-t{projection['cycle']}",
                "expected_revision": world["revision"],
                "observations": cited,
                "hypothesis": f"{mode} inspection at the current period will meet the latency budget.",
                "trial": {
                    "setting": "inspection",
                    "mode": mode,
                    "period_ms": profile["period_ms"],
                    "ttl_s": 30,
                },
                "prediction": {
                    "client_p95_ms_at_most": tests["p95_ms"],
                    "within_s": 20,
                },
                "revert_if": {"progress_sample_age_ms_above": 1000},
            }
    lines.append("WAIT for a new client window or ESCALATE to the owner.")
    lines.append("Choose one action from " + " | ".join(actions))
    data = "\n".join(lines)
    if len(data) > 4096 or "<|" in data or "\x00" in data:
        raise ValueError("unsupported prompt data")
    prompt = (
        "<|im_start|>system\nYou operate a record service. Decide from the evidence. "
        "Avoid unnecessary changes. Output only one action.<|im_end|>\n"
        "<|im_start|>user\n" + data + "<|im_end|>\n<|im_start|>assistant\n"
    )
    grammar = "root ::= " + " | ".join(map(json.dumps, actions))
    return prompt, grammar, actions


def usage(stderr):
    def count(pattern):
        match = re.search(rb"common_perf_print:\s+" + pattern, stderr)
        return int(match[1]) if match else None

    return {
        "input_tokens": count(rb"prompt eval time = [^\n]*/\s*(\d+) tokens"),
        "output_tokens": count(rb"eval time = [^\n]*/\s*(\d+) runs"),
        "cost_microusd": 0,
    }


def prompt_log(address):
    """New, owner-only sidecar in the private socket directory."""
    path = address.with_name(address.name + ".prompts.jsonl")
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")


def check_prompts(raw, audit):
    """Match the actual input text to every sent turn in the service log."""
    lines = audit.splitlines()
    header = json.loads(lines[0], object_pairs_hook=blind.unique) if lines else {}
    if header.get("model") != MODEL or header.get("effort") != EFFORT:
        raise ValueError("wrong E3 service audit")
    rows = {}
    for line in raw.splitlines():
        item = json.loads(line, object_pairs_hook=blind.unique)
        if set(item) != {"turn", "prompt", "grammar"} or item["turn"] in rows:
            raise ValueError("duplicate or malformed private prompt")
        rows[item["turn"]] = item
    matched = 0
    for line in lines[1:]:
        event = json.loads(line, object_pairs_hook=blind.unique)
        if event.get("status") != "sent":
            continue
        row = rows.pop(event["turn"], None)
        if row is None or any(blind.digest(row[name].encode()) != event[name + "_sha256"]
                              for name in ("prompt", "grammar")):
            raise ValueError("missing private prompt or input hash mismatch")
        matched += 1
    if not matched:
        raise ValueError("no sent turns to verify")
    return {"verified": matched, "unmatched_inputs": len(rows)}


def answer(raw, infer, *, prompts=None):
    if len(raw) > blind.LIMIT + 1 or not raw.endswith(b"\n"):
        raise ValueError("invalid input line")
    body = json.loads(raw.decode("utf-8"), object_pairs_hook=blind.unique)
    projection = body["projection"]
    if body != blind.request(projection, MODEL, EFFORT):
        raise ValueError("unexpected request")
    prompt, grammar, actions = menu(projection)
    if prompts is not None:
        prompts.write(blind.encoded(dict(turn=body["turn"], prompt=prompt, grammar=grammar)) + b"\n")
        prompts.flush()
        os.fsync(prompts.fileno())
    result = infer(prompt, grammar)
    token, sep, tail = result.stdout.partition(b" [end of text]")
    if not sep or tail.strip() or token.decode("ascii") not in actions:
        raise ValueError("invalid completion")
    choice = token.decode("ascii")
    reply = {
        "turn": body["turn"],
        "model": MODEL,
        "decision": actions[choice],
        "usage": usage(result.stderr),
    }
    audit = {
        "turn": body["turn"],
        "generation": projection["worker_generation"],
        "cycle": projection["cycle"],
        "prompt_sha256": blind.digest(prompt.encode()),
        "decision_sha256": blind.digest(blind.encoded(reply["decision"])),
        "grammar_sha256": blind.digest(grammar.encode()),
        "choice": choice,
        "usage": reply["usage"],
    }
    return reply, audit


def log(**event):
    print(json.dumps(event, sort_keys=True), flush=True)


def serve_one(listener, infer, *, prompts=None):
    conn, _ = listener.accept()
    start = time.monotonic()
    status, audit = "sent", {}
    try:
        with conn:
            conn.settimeout(1)
            with conn.makefile("rb") as source:
                reply, audit = answer(source.read(blind.LIMIT + 2), infer, prompts=prompts)
            conn.sendall(blind.encoded(reply) + b"\n")
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        status = type(exc).__name__
    log(status=status, elapsed_ms=round((time.monotonic() - start) * 1000), **audit)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--socket", required=True, type=Path)
    cli.add_argument("--check-audit", type=Path, help="compare recorded prompts offline and exit")
    args = cli.parse_args()
    address = args.socket
    parent = address.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        cli.error("socket directory must be private and owned by this user")
    if args.check_audit:
        try:
            path = address.with_name(address.name + ".prompts.jsonl")
            result = check_prompts(path.read_bytes(), args.check_audit.read_bytes())
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            cli.error(str(exc))
        print(json.dumps(result))
        return
    with sandbox() as (infer, signatures), socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(address))
        try:
            with prompt_log(address) as prompts:
                listener.listen()
                log(
                    model=MODEL,
                    effort=EFFORT,
                    options=OPTIONS,
                    timeout_s=TIMEOUT_S,
                    cost_microusd=0,
                    mounted_sha256=signatures,
                    worker_sha256=blind.digest(Path(__file__).read_bytes()),
                    bwrap_sha256=blind.digest(Path(BWRAP).read_bytes()),
                )
                while True:
                    serve_one(listener, infer, prompts=prompts)
        except KeyboardInterrupt:
            pass
        finally:
            address.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
