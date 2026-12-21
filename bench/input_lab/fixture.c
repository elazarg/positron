/* Guest-only firmware fixture. Present an invented absolute touchpad
 * to an unchanged copy of the study. The stimulus is a QEMU USB mouse
 * decoded independently by the regular v0.13.6 mouse driver. */
#include "driver.h"

extern const u8 workspace[];
extern const u32 length;
static const struct guid hid = {
    0x3ea93936, 0x6bf4, 0x49d6, {0xaa, 0x50, 0xd9, 0xf5, 0xb9, 0xad, 0x8c, 0xff}};
static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const u8 descriptor[] = {
    0x05, 13,   0x09, 5,    0xa1, 1,    0x85, 6, /* Digitizers / Touch Pad */
    0x09, 0x56, 0x15, 0,    0x27, 255,  255,  0,   0,    0x75, 16,   0x95, 1,    0x81,
    2, /* running count */
    0x05, 9,    0x09, 1,    0x25, 1,    0x75, 1,   0x81, 2,    0x75, 2,    0x81, 3, /* padding */
    0x05, 1,    0x09, 0x31, 0x09, 0x30, 0x26, 255, 15,   0x75, 12,   0x95, 2,    0x81,
    2, /* Y, X */
    0x75, 5,    0x95, 1,    0x81, 3,    0xc0};

typedef void (*callback)(u16, void *, void *);
static callback output;
static void *context;
static struct services *host;
static void *timer;
static unsigned held, active, ticks;
static int x = 2048, y = 2048;

static u64 describe_pad(void *p, u64 *size, u8 *data) {
    (void)p;
    if (*size < sizeof(descriptor)) return UNSUPPORTED;
    *size = sizeof(descriptor);
    for (unsigned i = 0; i < *size; ++i) data[i] = descriptor[i];
    return 0;
}

static void send(void) {
    u64 bits = ++ticks & 65535;
    bits |= active << 16;
    bits |= (u64)y << 19;
    bits |= (u64)x << 31;
    u8 raw[7];
    raw[0] = 6;
    for (int i = 0; i < 6; ++i) raw[i + 1] = bits >> (8 * i);
    output(7, raw, context);
}

static int bounded(int pos) {
    return pos < 0 ? 0 : pos > 4095 ? 4095 : pos;
}

static void tick(void *event, void *unused) {
    (void)event;
    (void)unused;
    if (!output) return;
    struct relative r;
    while (report(&r) > 0) {
        x = bounded(x + r.x);
        y = bounded(y - r.y);
        if (!r.left)
            held = active = 0;
        else if (!held)
            held = 1;
        send();
    }
    /* A quick press changes the counter but never actuates the switch. */
    if (held && !active && ++held == 51) {
        active = 1;
        send();
    }
}

static u64 listen(void *p, callback fn, void *ctx) {
    (void)p;
    if (output || !fn) return UNSUPPORTED;
    context = ctx;
    output = fn;
    held = active = 0;
    return host->set_timer(timer, 1, 100000);
}

static u64 cancel(void *p, callback fn) {
    (void)p;
    if (!output || fn != output) return UNSUPPORTED;
    output = 0;
    return host->set_timer(timer, 0, 0);
}

static struct {
    u64 (*describe)(void *, u64 *, u8 *);
    void *get, *set;
    u64 (*start)(void *, callback, void *);
    u64 (*stop)(void *, callback);
} protocol = {describe_pad, 0, 0, listen, cancel};

u64 efi_main(void *image, struct system *s) {
    host = s->bs;
    void *device = 0, *child = 0;
    struct loaded *parent = interface(host, image, &loaded_id);
    u8 *path = parent ? interface(host, parent->device, &path_id) : 0;
    /* The input image stays in memory. The device path only tells the
     * firmware on which volume to find the unmodified study module. */
    if (!path || !boot_mouse(host, image) || host->event(0x80000200, 8, tick, 0, &timer) ||
        host->install(&device, &hid, 0, &protocol) ||
        host->load(0, image, path, (void *)workspace, length, &child) || !child)
        return UNSUPPORTED;
    return host->start(child, 0, 0);
}
