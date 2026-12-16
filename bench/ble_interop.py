"""Optional independent ATT discovery and long read through the same QEMU USB path."""

import asyncio
import importlib.metadata
import json

from bench.ble_usb import boot
from bench.x86_ble import check, panel
from harness import ble_monitor, x86_ble as ble


async def test(radio, capture):
    from bumble import att, gatt_client

    class Bearer:
        EVENT_DISCONNECTION = "disconnection"
        handle = 1
        att_mtu = 23

        def on(self, event, callback):
            pass

        def on_att_mtu_update(self, mtu):
            self.att_mtu = mtu

        def send_l2cap_pdu(self, cid, pdu):
            check(cid == att.ATT_CID, "Unexpected channel")
            if pdu[0] == 0x52:
                radio.att(pdu, reply=False)
            else:
                client.on_gatt_pdu(att.ATT_PDU.from_bytes(radio.att(pdu)))

    radio.connect()
    key = bytes.fromhex(panel(capture())[0](0, 134, 32))
    client = gatt_client.Client(Bearer())
    mtu = await client.request_mtu(247)
    services = await client.discover_services()
    chars = await client.discover_characteristics([], None)
    targets = [c for c in chars if str(c.uuid).lower() == ble.CHARACTERISTIC]
    check(len(targets) == 1, "Missing POSITRON characteristic")

    class Link:
        can_stream = bool(targets[0].properties & 4)
        stream = False

        async def transfer(self, packet):
            for part in ble.fragments(packet):
                ack = not self.stream or bool(part[0] & 128)
                await client.write_value(targets[0], part, with_response=ack)
            return await client.read_value(targets[0])

    operator = ble.Operator(Link(), key)
    state, health = await ble_monitor.sample(operator)
    check(health is not None and state.next == 1, "Diagnostic long read mismatch")
    check(operator.fast, "Missing support for write commands")
    payload = bytes(range(256)) * 2
    write = await operator.write(256, payload)
    check(write.next == 2, "Expected a single upload receipt")
    data = await operator.read(256, len(payload))
    check(data == payload, "Long read mismatch")
    return {
        "bumble": importlib.metadata.version("bumble"),
        "diagnostic_bytes": len(state.data),
        "mtu": mtu,
        "services": len(services),
        "characteristics": len(chars),
        "verified": len(data),
        "radio": "usb-redir model",
        "physical": False,
    }


if __name__ == "__main__":
    with boot() as (radio, capture, _):
        print(json.dumps(asyncio.run(test(radio, capture)), indent=2))
