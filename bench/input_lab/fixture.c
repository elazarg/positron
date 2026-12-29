/* Guest-only firmware fixture. Present an invented absolute touchpad
 * to an unchanged copy of the study. The stimulus is a QEMU USB mouse
 * decoded independently by the regular portable mouse driver. */
#include "driver.h"

extern const u8 workspace[];
extern const u32 length;
extern const u32 auxiliary;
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
static unsigned held, active, ticks, travelled_x, travelled_y;
static int x = 2048, y = 2048;

static u64 describe_pad(void *p, u64 *size, u8 *data) {
    (void)p;
    if (*size < sizeof(descriptor)) return UNSUPPORTED;
    *size = sizeof(descriptor);
    for (unsigned i = 0; i < *size; ++i) data[i] = descriptor[i];
    return 0;
}

static void send(void) {
    /* Same descriptor in every boot. Only the behaviour of its first
     * field differs. A perfect copy cannot be separated by any stroke. */
    unsigned first[] = {++ticks, travelled_x, travelled_y, (unsigned)x};
    u64 bits = first[auxiliary] & 65535;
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
        travelled_x += r.x < 0 ? -r.x : r.x;
        travelled_y += r.y < 0 ? -r.y : r.y;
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

/* Two invented firmware records, in the reverse order to their catalog.
 * The test fails visibly if the lab sends either endpoint a request. */
static const struct guid io_id = {
    0xb60a3e6b, 0x18c4, 0x46e5, {0xa2, 0x9a, 0xc9, 0xa1, 0x06, 0x65, 0xa2, 0x8e}};
static const struct guid catalog_id = {
    0xda8cd7c4, 0x1c00, 0x49e2, {0x80, 0x3e, 0x52, 0x14, 0xe7, 0x01, 0x89, 0x4c}};
static const struct guid part = {0x10203040, 0x1234, 0x4678, {0xab, 0xcd, 1, 2, 3, 4, 5, 6}};
static const u32 places[] = {0x42, 0x63};
struct device {
    const struct guid *type;
    u32 index, revision, config, count;
    const u32 *address;
};
static const struct device available[] = {{&part, 8, 4, 9, 1, places + 1},
                                          {&part, 7, 4, 3, 1, places}};
static int requested;
static u64 unexpected(void *dev, u64 i, void *event, void *req, u64 *status) {
    (void)dev;
    (void)i;
    (void)event;
    (void)req;
    (void)status;
    requested = 1;
    return UNSUPPORTED;
}
static struct {
    u64 (*request)(void *, u64, void *, void *, u64 *);
    const struct guid *type;
    u32 index, revision;
    void *limits;
} endpoints[] = {{unexpected, &part, 7, 4, 0}, {unexpected, &part, 8, 4, 0}};
static u64 enumerate(void *obj, const struct device **out) {
    (void)obj;
    if (*out == available + 1) return 0x800000000000000eULL;
    *out = *out ? available + 1 : available;
    return 0;
}
static struct {
    u64 (*next)(void *, const struct device **);
    void *rate;
} catalog = {enumerate, 0};
static int metadata(void) {
    void *a = 0, *b = 0, *c = 0;
    return !host->install(&a, &io_id, 0, endpoints) &&
           !host->install(&b, &io_id, 0, endpoints + 1) &&
           !host->install(&c, &catalog_id, 0, &catalog);
}

static u64 listen(void *p, callback fn, void *ctx) {
    (void)p;
    if (requested || output || !fn) return UNSUPPORTED;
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
    if (!path || !metadata() || !boot_mouse(host, image) ||
        host->event(0x80000200, 8, tick, 0, &timer) || host->install(&device, &hid, 0, &protocol) ||
        host->load(0, image, path, (void *)workspace, length, &child) || !child)
        return UNSUPPORTED;
    return host->start(child, 0, 0);
}
