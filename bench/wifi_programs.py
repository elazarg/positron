"""Pinned Wi-Fi programs and the headers charged to each trial."""

from dataclasses import dataclass
from pathlib import Path

from bench import wifi_beacon as beacon
from bench import wifi_board as board
from bench import wifi_join as join

INIT_SHA = "9e5b91d35e640e44c7893dcdcc6dfd43a8720001bd6c80bc96457869d4687c31"
LOCAL_STOP_SHA = "7efb8698f721daec63d5a2d55860555c83562c6631051ec08f13d748b95f6ad9"
PAGING_SHA = "fe45cf50598a5f1b09e57786a7a67662b9744bc4258237cd7efb424c3d1618a8"
PHY_SHA = "c126909fef340010c2037b038ce27fef00497dd79fa2c203e098e0ee1dc811aa"
PROFILE_SHA = "7e53fee982d4f60daff32125cd8b43abdfabec8630893127df8a6efa9a749d40"
STATION_SHA = "83c05cd283245e74216ae81aa521dc6d04c4c0d749cf95c237cfe2bbc9b8698a"
AUX_SHA = "2fbcdc0bfe87b7df0962fccef1fef31750839042ef39d535767b84811cce68d2"
CHANNEL_ONE = ("station", "aux", *beacon.DIRECT, *join.MODES)
PROFILE = ("profile", *CHANNEL_ONE, *beacon.ROUTER)
APPLY_PHY = ("phy", *PROFILE)
PAGED = ("paging", *APPLY_PHY)
RUNTIME = ("runtime", *PAGED)
RUNTIME_SHA = "88e327ebed6ddaf8e5a20e2c07bfa41367a14a9a01aa897ed3438c502e51aa58"
CONTINUE = ("settings", "calibrate")
RING_SHA = "e3deeef4cb64010f8eaf58b5444a3dc9ead14370bb16a28a7bdbe3e7c49b9ff1"
LOAD_SHA = "e6a62ef6702ca26850b9cbd8c781f32e0a695bf7cc6d25a48cbe4029982e3ccf"
QUEUE_SHA = "a5332149559c2231c44a5d05c5b89cd94f6cc59d7916c5da77c61a495d810e39"
COMMAND_SHA = "bc551a14cc928c34bf85755ec4528b852c02e40896aa7234d3e181cd8f0e465c"


@dataclass(frozen=True)
class Program:
    name: str
    version: int
    expected: str
    headers: tuple[str, ...] = ()

    def build(self, tmp, prior):
        source = Path(__file__).with_name(f"wifi_{self.name}.c")
        return board.template(
            tmp,
            source,
            self.version,
            self.expected,
            prior=prior,
            includes=tuple(
                source.with_name(name) for name in ("wifi_live.h", *self.headers)
            ),
        )


def receive(mode):
    if not mode:
        return Program("ring", 23, RING_SHA, ("wifi_radio.h",))
    return Program("ring", 30, QUEUE_SHA, ("wifi_radio.h", "wifi_queues.h"))


def continuation(mode):
    if mode == "settings":
        return Program("init", 39, INIT_SHA, ("wifi_queues.h",))
    if mode == "calibrate":
        return Program("init", 63, LOCAL_STOP_SHA, ("wifi_queues.h",))
    raise ValueError("No INIT continuation for this mode")


def loader(mode, *, catalog=False):
    if mode in PAGED:
        station = join.recorded_program if catalog else join.program
        version, expected = {
            **dict.fromkeys(beacon.ROUTER, (45, beacon.TEMPLATE)),
            **dict.fromkeys(beacon.DIRECT, (46, beacon.DIRECT_TEMPLATE)),
            **{m: station(m) for m in join.MODES},
            "aux": (50, AUX_SHA),
            "station": (47, STATION_SHA),
            "profile": (41, PROFILE_SHA),
            "phy": (40, PHY_SHA),
            "paging": (38, PAGING_SHA),
        }[mode]
        headers = (
            "wifi_runtime.h",
            "wifi_error.h",
            "wifi_queues.h",
            "wifi_scheduler.h",
            "wifi_paging.h",
        )
        if mode in APPLY_PHY:
            headers += ("wifi_phy.h",)
        if mode in PROFILE:
            headers += ("wifi_profile.h",)
        if mode in beacon.MODES:
            headers += ("wifi_beacon.h",)
        if mode == "station":
            headers += ("wifi_station.h",)
        if mode == "aux":
            headers += ("wifi_aux.h",)
        if mode in join.MODES:
            headers += (
                "wifi_aux.h",
                "wifi_station.h",
                "wifi_join.h",
                "wifi_join_run.h",
            )
            if mode in join.PAIRED:
                headers += ("wifi_keys.h", "wifi_rsn.h", "wifi_wpa.h", "wifi_wpa_run.h")
            if mode in join.APPLICATION:
                headers += ("wifi_mac.h", "wifi_message.h")
                if mode not in join.SERVICES:
                    headers += ("wifi_message_run.h",)
            if mode in join.TRANSFERS:
                headers += ("wifi_transfer.h", "wifi_transfer_run.h")
            if mode in join.SERVICES:
                headers += ("wifi_associated.h", "wifi_receive.h", "wifi_service.h")
            if mode in join.BOOKS:
                headers += ("wifi_handbook.h", "wifi_handbook_run.h")
            if mode == "linked":
                headers += ("wifi_linked.h",)
    elif mode in RUNTIME:
        version, expected = 35, RUNTIME_SHA
        headers = ("wifi_runtime.h", "wifi_error.h")
    elif mode in ("command", "no-kick", *CONTINUE):
        version, expected = 31, COMMAND_SHA
        headers = ("wifi_queues.h", "wifi_send.h", "wifi_scheduler.h")
    elif mode is None:
        version, expected = 27, LOAD_SHA
        headers = ("wifi_error.h",)
    else:
        raise ValueError(f"Unknown Wi-Fi mode {mode}")
    return Program("load", version, expected, headers)
