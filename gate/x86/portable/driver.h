/* The workspace owns the request for the lifetime of the child image.
 * Only the boot service driver may return function pointers. A dashboard
 * probe returns copied descriptions, valid after the EFI app exits. */
#ifndef POSITRON_PORTABLE_DRIVER_H
#define POSITRON_PORTABLE_DRIVER_H
#include "platform.h"

struct loaded {
    u32 revision;
    void *parent, *system, *device, *path, *reserved;
    u32 options_size;
    void *options;
};
OFFSET(loaded, device, 24);
OFFSET(loaded, options, 56);
static const struct guid loaded_id = {
    0x5b1b31a1, 0x9562, 0x11d2, {0x8e, 0x3f, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};

/* bind and report return 1 for signed movement or USB_POSITION for
 * normalized 0..65535 coordinates in the same x,y slots. Zero means
 * unavailable or idle. A negative report cancels any outstanding press. */
enum { USB_POSITION = 2 };
struct mouse_api {
    int (*bind)(void);
    int (*changed)(void);
    int (*report)(struct relative *);
    int (*stop)(void);
};

#define DRIVER_ABI 0x31565244534f50ULL
enum { MOUSE = 1, PROBE, SWITCH };
struct request {
    u64 abi;
    unsigned operation, result;
    struct mouse_api mouse;
    const struct machine *machine;
    char hardware[32], support[64];
};

static inline struct request *request(void *image, struct system *s) {
    if (!image || !s || !s->bs) return 0;
    struct loaded *child = interface(s->bs, image, &loaded_id);
    if (!child || !child->parent || !child->device || child->options_size != sizeof(struct request) ||
        ((u64)child->options & 7))
        return 0;
    struct request *r = child->options;
    return r && r->abi == DRIVER_ABI ? r : 0;
}

struct fingerprint {
    u32 size;
    u8 digest[32];
};
extern const struct fingerprint mouse_pin, pack_pin;
unsigned run_driver(struct services *, void *, struct request *);
int boot_mouse(struct services *, void *);
void watch_usb(struct services *);
int usb_changed(void);
int report(struct relative *);
#endif
