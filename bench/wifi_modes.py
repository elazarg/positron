"""Wi-Fi CLI modes, live dashboard titles and final operator feedback."""

from pathlib import Path

from bench import wifi_beacon as beacon
from bench import wifi_board as board
from bench import wifi_join as join
from bench import wifi_programs as programs

# Each command has one brief dashboard title and one CLI explanation.
MODES = {
    "settings": (
        "Read settings",
        "read PHY masks and regulatory settings after the version check",
    ),
    "calibrate": (
        "Calibrate radio",
        "also configure antennas and collect INIT calibration results",
    ),
    "resident": (
        "Start Wi-Fi service",
        "run the signed station alongside the dashboard on the service receiver",
    ),
    "handbook": (
        "Load handbook",
        "verify a single 1 MiB archive with wifi_pair --handbook and recover a lost receipt",
    ),
    "library": (
        "Open Wi-Fi library",
        "request several 1 MiB guides on the same link with wifi_pair --library",
    ),
    "linked": (
        "Keep Wi-Fi up",
        "verify eight objects on one association with wifi_pair --echo",
    ),
    "transfer-window": (
        "Test 3 at a time",
        "request 24 Mbps and submit up to three return blocks per batch",
    ),
    "transfer-24": (
        "Request 24 Mbps",
        "request 24 Mbps for the return blocks of the same transfer",
    ),
    "transfer": (
        "Transfer 16 KiB",
        "verify a generated 16 KiB object both ways with wifi_pair --echo",
    ),
    "message": (
        "Test Wi-Fi reply",
        "check one authenticated Wi-Fi reply from wifi_pair --echo",
    ),
    "authorize": (
        "Test WPA2",
        "test WPA2 with the enrolled ThinkPad group on channel 1",
    ),
    "associate": (
        "Join ThinkPad",
        "associate with the private ThinkPad group on channel 1",
    ),
    "associate-control": (
        "Check direct peer",
        "confirm the local group without sending a connection request",
    ),
    "aux": (
        "Test empty TX queue",
        "test the lifetime of an empty auxiliary transmit queue",
    ),
    "station": (
        "Test station",
        "add, bind and remove an unassociated managed station on channel 1",
    ),
    "direct": (
        "Hear ThinkPad",
        "listen for the ThinkPad's POSITRON group on channel 1",
    ),
    "direct-control": (
        "Direct control",
        "same passive channel 1 request with an impossible match",
    ),
    "beacon": (
        "Listen on ch 36",
        "listen for the connected lab router on channel 36, once",
    ),
    "beacon-control": (
        "Beacon control",
        "same passive listen with an impossible address",
    ),
    "profile": (
        "Read radio profile",
        "after PHY setup, configure coexistence and query the current profile",
    ),
    "phy": (
        "Apply calibration",
        "apply the complete calibration to the runtime after paging",
    ),
    "paging": (
        "Runtime paging",
        "start runtime and send the signed image's paging layout",
    ),
    "runtime": (
        "INIT then runtime",
        "calibrate, reset, then check for ALIVE from the runtime image",
    ),
    "command": ("Read NVM version", "read four cached software version bytes"),
    "no-kick": ("Queue control", "prepare the command without advancing its queue"),
}


def parser(description):
    p = board.parser(description)
    p.add_argument(
        "--journal",
        type=Path,
        metavar="NEW_FILE",
        help="private Wi-Fi job receipts (automatic for a controller session)",
    )
    p.add_argument(
        "--progress", action="store_true", help="report to the dashboard and stderr"
    )
    options = p.add_mutually_exclusive_group()
    for mode, (_, help_text) in MODES.items():
        options.add_argument(
            f"--{mode}", dest="mode", action="store_const", const=mode, help=help_text
        )
    options.add_argument(
        "--bare", action="store_true", help="omit the scheduler's mode"
    )
    p.add_argument(
        "--interactive",
        action="store_true",
        help="accept status and stop, plus send N (--resident) or handbook and reference (--library). Add --progress for input cues with --resident",
    )
    p.add_argument(
        "--compare-edits",
        action="store_true",
        help="alternate full and compact dashboard checks with --library --interactive --progress",
    )
    return p


def title(mode, bare):
    if not mode:
        return "Bare control" if bare else "INIT trial"
    return MODES[mode][0]


def outcome(result, bare):
    """Report what this particular trial established, including its limits."""
    if result["platform"] != "physical":
        return (
            "passed",
            "Guest shutdown",
            "No radio. Translation off.",
            "Test on hardware",
        )
    if not result.get("stop_confirmed") or not result["translation_off"]:
        return ("unknown", "DMA shutdown", "Stop unverified", "Keep pages reserved")
    if result.get("runtime_skipped"):
        return ("blocked", "Runtime skipped", "Check calibration", "Inspect records")
    if result.get("mode") in programs.APPLY_PHY:
        if (
            result["alive"]
            and result["load"].get("paging", {}).get("passed")
            and result["load"].get("phy", {}).get("passed")
        ):
            if result["mode"] in programs.PROFILE:
                row = result["load"].get("profile", {})
                if not row.get("passed"):
                    return ("failed", "Radio profile", "Offline", "Inspect reply")
                if result["mode"] in beacon.MODES:
                    return beacon.outcome(
                        result["load"].get("beacon", {}), result["mode"]
                    )
                if result["mode"] in join.MODES:
                    return join.outcome(result["load"].get("join", {}), result["mode"])
                if result["mode"] == "station":
                    station = result["load"].get("station", {})
                    if station.get("passed"):
                        return (
                            "passed",
                            "Station tested",
                            "6 replies. Offline",
                            "Check TX queue",
                        )
                    if station.get("stage") == 1:
                        return ("blocked", "Channel 1", "Offline", "Check radio flags")
                    return ("failed", "Station setup", "Offline", "Inspect replies")
                if result["mode"] == "aux":
                    queue = result["load"].get("aux", {})
                    if queue.get("passed"):
                        return (
                            "passed",
                            "TX queue tested",
                            "Empty. Offline",
                            "Check peer join",
                        )
                    if queue.get("stage") == 1:
                        return ("blocked", "TX queue", "Offline", "Check setup")
                    return ("failed", "TX queue", "Offline", "Inspect replies")
                valid = bool(row["channel_36"] & 1)
                return (
                    "passed",
                    "Radio profile",
                    "Ch 36 valid. Offline" if valid else "Ch 36 off. Offline",
                    "Check beacon" if valid else "Check channel",
                )
            return (
                "passed",
                "PHY configured",
                "13 replies. Offline.",
                "Check RF policy",
            )
        return ("failed", "PHY setup", "Offline", "Inspect replies")
    if result.get("mode") == "paging":
        if result["alive"] and result["load"].get("paging", {}).get("passed"):
            return ("passed", "Paging reply", "Runtime offline", "Check PHY records")
        return ("failed", "Runtime paging", "Check cache and reply", "Inspect report")
    if result.get("mode") == "runtime":
        if result["alive"]:
            return ("passed", "Runtime ALIVE", "Offline. Radio reset.", "Check paging")
        return ("failed", "Runtime start", "No verified ALIVE", "Check load report")
    if "mode" in result:
        cmd = result["load"].get("command", {})
        if not cmd.get("passed"):
            return ("failed", "Command trial", "No verified result", "Inspect queue")
        if result["mode"] in programs.CONTINUE:
            trial = result.get("init", {})
            if not trial.get("passed"):
                return ("failed", "INIT incomplete", "Inspect steps", "Check radio")
            if result["mode"] == "settings":
                return ("passed", "Settings read", "Offline", "Try calibration")
            return ("passed", "INIT complete", "Offline", "Check PHY records")
        if result["mode"] == "no-kick":
            return (
                "passed",
                "Queue control",
                "No send. No reply in 200 ms.",
                "Send cache read",
            )
        return (
            "passed",
            "Firmware replied",
            f"NVM {cmd['nvm_version']}. Offline.",
            "Check calibration",
        )
    if bare and result["stopped"]:
        return (
            "passed",
            "Bare control",
            "Error 0x1044. DMA stopped.",
            "Review control",
        )
    if not bare and result["alive"]:
        return (
            "passed",
            "INIT replied",
            "ALIVE, DMA stopped. Offline.",
            "Check first command",
        )
    return (
        "failed",
        "INIT trial",
        "Unexpected firmware result",
        "Inspect trial report",
    )
