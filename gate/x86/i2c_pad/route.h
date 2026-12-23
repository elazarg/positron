/* The parent resolves a powered HID device to an EFI controller, bus
 * configuration and 7-bit address. All fields stay valid until stop.
 * ready returns 1 with a monotonic millisecond timestamp, 0 if idle,
 * or a negative value if the event source failed. */
#ifndef POSITRON_PAD_ROUTE_H
#define POSITRON_PAD_ROUTE_H
#include "driver.h"
#include "pad.h"
struct pad_route {
    void *controller;
    u32 configuration, address, descriptor;
    int (*ready)(u64 *);
};
static const struct guid route_id = {
    0x4d25cfad,0x123b,0x4da0,{0xad,0xa1,0x23,0x87,0x36,0xef,0x92,0x75}};

/* PI I2C protocols. The host is used only for its child relationships. */
static const struct guid pad_host_id = {
    0xa5aab9e3,0xc727,0x48cd,{0x8b,0xbf,0x42,0x72,0x33,0x85,0x49,0x48}};
static const struct guid pad_enum_id = {
    0xda8cd7c4,0x1c00,0x49e2,{0x80,0x3e,0x52,0x14,0xe7,1,0x89,0x4c}};
static const struct guid pad_io_id = {
    0xb60a3e6b,0x18c4,0x46e5,{0xa2,0x9a,0xc9,0xa1,6,0x65,0xa2,0x8e}};
struct pad_device {
    const struct guid *id;
    u32 index, revision, configuration, count;
    const u32 *addresses;
};
struct pad_catalog {
    u64 (*next)(struct pad_catalog *, const struct pad_device **);
    void *frequency;
};
struct pad_endpoint {
    struct pad_io io;
    const struct guid *id;
    u32 index, revision;
    const void *limits;
};
struct pad_open_info {
    void *agent, *controller;
    u32 attributes, count;
};
typedef u64 (*pad_info_fn)(void *, const struct guid *, struct pad_open_info **, u64 *);
typedef u64 (*pad_free_fn)(void *);
OFFSET(pad_device, addresses, 24);
OFFSET(pad_endpoint, id, 8);
OFFSET(pad_endpoint, index, 16);
OFFSET(services, maintenance, 296);
OFFSET(services, pool, 64);
#endif
