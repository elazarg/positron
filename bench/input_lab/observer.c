/* One bounded recording. Display frames are one-way.
 * A local key may opt into a dedicated USB Debug Class serial link. */
#include "monitor.h"
#define BLE_BOOT
#include "../../gate/x86/draw.h"

/* The control workspace owns the font and provides the same primitives
 * to its input module on a separate logical canvas. */
static const struct screen *surface(u32 *data, unsigned stride) {
    static struct screen view;
    view = (struct screen){.origin = data, .stride = stride, .scale = 1, .format = 1};
    return &view;
}

static struct services *bs;
static const struct guid link_ids[] = {
    {0xa19832b9, 0xac25, 0x11d3, {0x9a, 0x2d, 0, 0x90, 0x27, 0x3f, 0xc1, 0x4d}},    /* SNP */
    {0x03c4e603, 0xac28, 0x11d3, {0x9a, 0x2d, 0, 0x90, 0x27, 0x3f, 0xc1, 0x4d}},    /* PXE */
    {0x1b0fb9bf, 0x699d, 0x4fdd, {0xa7, 0xc3, 0x25, 0x46, 0x68, 0x1b, 0xf6, 0x3b}}, /* WiFi2 */
    {0x62960cf3, 0x40ff, 0x4263, {0xa7, 0x7c, 0xdf, 0xde, 0xbd, 0x19, 0x1b, 0x4b}}, /* BT */
    {0x8f76da58, 0x1f99, 0x4275, {0xa4, 0xec, 0x47, 0x56, 0x51, 0x5b, 0x1c, 0xe8}}, /* BLE */
};

static u32 crc(const u8 *p, unsigned n) {
    u32 v = ~0u;
    for (unsigned i = 0; i < n; ++i) {
        v ^= p[i];
        for (int j = 0; j < 8; ++j) v = (v >> 1) ^ ((v & 1) ? 0xedb88320u : 0);
    }
    return ~v;
}
static void put(u8 *p, u32 v) {
    for (int i = 0; i < 4; ++i, v >>= 8) p[i] = v;
}
static u32 get(const u8 *p) {
    return p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24;
}

static void encode(const struct stream *s, unsigned pos, u8 *p) {
    for (int i = 0; i < 6; ++i) p[i] = "PSIN01"[i];
    put(p + 6, s->id);
    put(p + 10, s->size);
    put(p + 14, pos);
    p[18] = s->cue;
    p[19] = s->done;
    unsigned idle = s->idle > 65535 ? 65535 : s->idle;
    p[20] = idle;
    p[21] = idle >> 8;
    for (unsigned i = 0; i < CHUNK; ++i) p[22 + i] = pos + i < s->size ? s->data[pos + i] : 0;
    put(p + 102, crc(p, 102));
}
static void display(const struct stream *s, unsigned page, u8 grid[37][37]) {
    u8 p[FRAME];
    encode(s, page * CHUNK, p);
    optical(p, grid);
}

struct pipe {
    u8 in, out;
};
static int serial(struct usb *u, struct pipe *ep) {
    u8 face[9];
    /* General-purpose debug interface with exactly two bulk pipes.
     * No VID/PID, vendor request, configuration change or port reset. */
    if (!u || !u->interface || !u->endpoint || !u->bulk || u->interface(u, face) || face[0] != 9 ||
        face[1] != 4 || face[3] || face[4] != 2 || face[5] != 0xdc || face[6] != 2 || face[7] != 1)
        return 0;
    *ep = (struct pipe){0};
    for (int i = 0; i < 2; ++i) {
        u8 d[7];
        if (u->endpoint(u, i, d) || d[0] != 7 || d[1] != 5 || !(d[2] & 15) || (d[2] & 0x70) ||
            d[3] != 2 || d[4] || d[5] != 4)
            return 0;
        if (d[2] & 0x80)
            ep->in = d[2];
        else
            ep->out = d[2];
    }
    return ep->in && ep->out;
}

static u8 count(const struct guid *id, void **only) {
    static void *devices[256];
    unsigned partial = 0, n = handles(bs, id, devices, 256, &partial);
    if (only) {
        unsigned found = 0;
        struct pipe ep;
        for (unsigned i = 0; i < n; ++i)
            if (devices[i] && serial(interface(bs, devices[i], id), &ep)) {
                *only = devices[i];
                ++found;
            }
        n = found;
    }
    return partial || n >= 255 ? 255 : n;
}

static void inventory(u8 counts[LINKS]) {
    for (unsigned i = 0; i < LINKS - 1; ++i) counts[i] = count(&link_ids[i], 0);
    void *only = 0;
    counts[LINKS - 1] = count(&usb_id, &only);
}

static struct pipe ep;
static void *requested, *attached;
static struct usb *device;
static unsigned offset, previous;
static u64 supports(struct binding *d, void *dev, void *path) {
    (void)d;
    (void)path;
    return dev && dev == requested && !attached ? 0 : UNSUPPORTED;
}
static u64 start(struct binding *d, void *dev, void *path) {
    if (supports(d, dev, path)) return UNSUPPORTED;
    void *u = 0;
    u64 status = bs->open(dev, &usb_id, &u, d->handle, dev, 0x10);
    if (status) return status;
    if (!serial(u, &ep)) {
        bs->release(dev, &usb_id, d->handle, dev);
        return UNSUPPORTED;
    }
    attached = dev;
    device = u;
    offset = 0;
    return 0;
}
static u64 stop(struct binding *d, void *dev, u64 count, void **children) {
    (void)children;
    if (!dev || dev != attached || count) return UNSUPPORTED;
    device = 0;
    u64 status = bs->release(dev, &usb_id, d->handle, dev);
    if (!status) attached = 0;
    return status;
}
static struct binding link_driver = {
    .supported = supports, .start = start, .stop = stop, .version = 0x10};
static const char *connect(int on) {
    if (attached) {
        device = 0;
        if (bs->disconnect(attached, link_driver.handle, 0) || attached)
            return "USB stop failed. Link disabled.";
    }
    if (!on) return 0;
    if (!link_driver.handle || !bs->open || !bs->release || !bs->connect || !bs->disconnect)
        return "USB driver services unavailable.";
    void *dev = 0;
    if (count(&usb_id, &dev) != 1) return "Need one USB debug interface.";
    void *drivers[] = {link_driver.image, 0};
    requested = dev;
    bs->connect(dev, drivers, 0, 0);
    requested = 0;
    return device ? 0 : "Debug interface unavailable.";
}

typedef u64 (*bulk_fn)(struct usb *, u8, void *, u64 *, u64, u32 *);
OFFSET(usb, bulk, 8);
static int control(const struct stream *s, const u8 *p) {
    /* One small datagram per turn. Partial, coalesced and stale commands
     * are ignored. A fresh frame tells the sender what actually happened. */
    if (get(p + 12) != crc(p, 12) || get(p + 6) != s->id || p[10] != s->cue) return 0;
    for (int i = 0; i < 6; ++i)
        if (p[i] != "PSIC01"[i]) return 0;
    u8 key = p[11];
    if (key == 'r' || (s->cue == NO_CUE && key >= '1' && key <= '4') || (s->cue < 7 && key == '\r'))
        return key;
    return 0;
}

static int exchange(const struct stream *s) {
    if (!device) return -1;
    struct usb *u = device;
    bulk_fn transfer = (bulk_fn)u->bulk;
    u8 p[1024];
    if (previous != s->id || offset >= s->size) offset = 0;
    previous = s->id;
    encode(s, offset, p);
    u64 n = FRAME;
    u32 result = 0;
    if (transfer(u, ep.out, p, &n, 8, &result) || result || n != FRAME || device != u) return -1;
    offset += CHUNK;
    n = sizeof(p);
    u64 status = transfer(u, ep.in, p, &n, 2, &result);
    if (device != u) return -1;
    if (status == 0x8000000000000012ULL || (status && (result == 0x40 || result == 0x10))) return 0;
    if (status || result) return -1;
    return n == 16 ? control(s, p) : 0;
}

static const struct stream *current;
static struct companion *peer;
static void pull(u32 trial, u32 pos, u8 frame[FRAME]) {
    if (trial != current->id || pos % CHUNK || pos >= current->size) pos = 0;
    encode(current, pos, frame);
}
static int service(const struct stream *s) {
    u8 command[16] = {0};
    current = s;
    peer->poll(pull, command);
    current = 0;
    return control(s, command);
}

u64 efi_main(void *, struct system *);
typedef u64 (*remove_fn)(void *, const struct guid *, void *);
OFFSET(services, other_handle, 136);
u64 lab_main(void *image, struct system *s) {
    static const struct guid binding_id = {
        0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};
    static struct observer observer = {inventory, display,      connect, exchange, 0,
                                       service,   describe_i2c, owner,   surface,  box,
                                       text,      decimal,      lesser};
    if (!image || !s || s->header.signature != 0x5453595320494249ULL ||
        s->header.size < sizeof(*s) || !s->bs || s->bs->header.signature != 0x56524553544f4f42ULL ||
        s->bs->header.size < sizeof(*s->bs))
        return UNSUPPORTED;
    bs = s->bs;
    struct loaded *app = interface(bs, image, &loaded_id);
    peer = app && app->parent ? interface(bs, app->parent, &companion_id) : 0;
    observer.peer = peer;
    remove_fn remove = (remove_fn)bs->other_handle[1];
    if (!bs->install || !remove || bs->install(&image, &observer_id, 0, &observer))
        return efi_main(image, s);
    link_driver.image = link_driver.handle = image;
    if (bs->install(&link_driver.handle, &binding_id, 0, &link_driver)) link_driver.handle = 0;
    u64 status = efi_main(image, s);
    /* Startup can return early when the workspace cannot open a console. */
    if((link_driver.handle && remove(link_driver.handle,&binding_id,&link_driver)) ||
       remove(image,&observer_id,&observer)) for(;;) bs->stall(100000);
    return status;
}
