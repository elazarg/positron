/* One source per attempt. Firmware pointer services are already decoded
 * and may combine devices. Only an identified HID collection or an
 * unclaimed USB boot mouse can supply a raw trial. */
#include "input.h"

static const struct guid hid_id = {
    0x3ea93936, 0x6bf4, 0x49d6, {0xaa, 0x50, 0xd9, 0xf5, 0xb9, 0xad, 0x8c, 0xff}};
static const struct guid i2c_id = {
    0xb60a3e6b, 0x18c4, 0x46e5, {0xa2, 0x9a, 0xc9, 0xa1, 0x06, 0x65, 0xa2, 0x8e}};
static const struct guid simple_id = {
    0x31878c87, 0x0b75, 0x11d5, {0x9a, 0x4f, 0, 0x90, 0x27, 0x3f, 0xc1, 0x4d}};
static const struct guid absolute_id = {
    0x8d59d32b, 0xc655, 0x4ae9, {0x9b, 0x15, 0xf2, 0x59, 0x04, 0x99, 0x2a, 0x43}};
static const struct guid binding_id = {
    0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};

typedef void (*notify_fn)(u16, void *, void *);
struct hid {
    u64 (*descriptor)(struct hid *, u64 *, void *);
    void *get, *set;
    u64 (*listen)(struct hid *, notify_fn, void *);
    u64 (*cancel)(struct hid *, notify_fn);
};
OFFSET(hid, listen, 24);
static const struct guid *const ids[] = {0, &hid_id, &usb_id, &simple_id, &absolute_id};

static struct services *bs;
static void *image, *attached, *requested, *port;
static enum source selected;
static struct layout *schema;
static u8 endpoint, number, restore;
enum { QUEUE = 128 };
static struct packet entries[QUEUE];
static unsigned head, tail, lost;

static void invalidate(void) {
    __atomic_store_n(&lost, 1, __ATOMIC_RELEASE);
}

static void push(const u8 *data, u64 n) {
    unsigned pos = __atomic_load_n(&tail, __ATOMIC_RELAXED), next = (pos + 1) % QUEUE;
    if (!data || !n || n > MAX_PACKET || next == __atomic_load_n(&head, __ATOMIC_ACQUIRE)) {
        invalidate();
        return;
    }
    entries[pos].bytes = n;
    for (unsigned i = 0; i < n; ++i) entries[pos].data[i] = data[i];
    __atomic_store_n(&tail, next, __ATOMIC_RELEASE);
}

static u64 interrupt(void *data, u64 n, void *context, u32 error) {
    (void)context;
    if (error)
        invalidate();
    else
        push(data, n);
    return 0;
}

static void input(u16 n, void *data, void *ctx) {
    const struct layout *l = ctx;
    const u8 *p = data;
    if (l->id && p && n) {
        if (*p != l->id) return;
        ++p;
        --n;
    }
    push(p, n);
}

static int touch(struct hid *h, struct layout *l) {
    static u8 descriptor[4096];
    u64 size = sizeof(descriptor);
    return h && h->descriptor && h->listen && h->cancel && !h->descriptor(h, &size, descriptor) &&
           size <= sizeof(descriptor) && touch_fields(l, descriptor, size);
}

static int mouse(struct usb *u, u8 *face) {
    return u && u->interface && !u->interface(u, face) && face[0] == 9 && face[1] == 4 &&
           !face[3] && face[4] == 1 && face[5] == 3 && face[6] == 1 && face[7] == 2;
}

static int protocol(struct usb *u, u8 mode) {
    u8 request[8] = {0x21, 11, mode, 0, number, 0, 0, 0};
    u32 status = 0;
    return !u->control(u, request, 2, 100, 0, 0, &status) && !status;
}

static int listen(struct usb *u) {
    u8 face[9], ep[7], mode = 255;
    if (!mouse(u, face) || !u->endpoint || !u->control || !u->interrupt || u->endpoint(u, 0, ep) ||
        ep[0] != 7 || ep[1] != 5 || (ep[2] & 0xf0) != 0x80 || !(ep[2] & 15) || (ep[3] & 3) != 3 ||
        ep[4] < 3 || ep[4] > MAX_PACKET || ep[5] || !ep[6])
        return 0;
    number = face[2];
    u8 request[8] = {0xa1, 3, 0, 0, number, 0, 1, 0};
    u32 status = 0;
    if (u->control(u, request, 0, 100, &mode, 1, &status) || status || mode > 1) return 0;
    if (mode && !protocol(u, 0)) return 0;
    if (!u->interrupt(u, ep[2], 1, 8, ep[4], interrupt, 0)) {
        endpoint = ep[2];
        restore = mode;
        return 1;
    }
    if (mode) protocol(u, 1);
    return 0;
}

static u64 supports(struct binding *d, void *device, void *path) {
    (void)d;
    (void)path;
    return device && device == requested && !attached ? 0 : UNSUPPORTED;
}

static u64 start(struct binding *d, void *device, void *path) {
    if (supports(d, device, path)) return UNSUPPORTED;
    /* No exclusive opens. A driver that already owns the device wins. */
    void *io = 0;
    u64 status = bs->open(device, ids[selected], &io, d->handle, device, 0x10);
    if (status) return status;
    struct hid *h = io;
    if (selected == USB_RAW ? listen(io) : touch(h, schema) && !h->listen(h, input, schema)) {
        port = io;
        attached = device;
        return 0;
    }
    bs->release(device, ids[selected], d->handle, device);
    return UNSUPPORTED;
}

static u64 stop(struct binding *d, void *device, u64 count, void **children) {
    (void)children;
    if (count || !device || device != attached) return UNSUPPORTED;
    invalidate();
    if (port) {
        struct usb *u = port;
        struct hid *h = port;
        u64 status =
            selected == USB_RAW ? u->interrupt(u, endpoint, 0, 0, 0, 0, 0) : h->cancel(h, input);
        if (status) return status;
        if (selected == USB_RAW && restore) protocol(u, 1);
        port = 0;
    }
    u64 status = bs->release(device, ids[selected], d->handle, device);
    if (!status) attached = 0;
    return status;
}

void setup(struct services *host, void *owner) {
    bs = host;
    image = owner;
}

static void *scan(enum source kind, unsigned *count, unsigned *partial) {
    static void *list[256];
    unsigned n = handles(bs, ids[kind], list, 256, partial);
    void *device = 0;
    *count = 0;
    for (unsigned i = 0; i < n; ++i) {
        void *io = list[i] ? interface(bs, list[i], ids[kind]) : 0;
        u8 face[9];
        struct layout l;
        if (!io) {
            *partial = 1;
            continue;
        }
        if (kind == USB_RAW && !mouse(io, face)) continue;
        if (kind == TOUCH && !touch(io, &l)) continue;
        device = list[i];
        ++*count;
    }
    return device;
}

void inspect(struct survey *s) {
    static void *list[256];
    s->incomplete = 0;
    /* Count only. A bus endpoint alone cannot identify a touchpad. */
    s->i2c = handles(bs, &i2c_id, list, 256, &s->incomplete);
    s->candidates = handles(bs, &hid_id, list, 256, &s->incomplete);
    for (unsigned k = TOUCH; k < SOURCES; ++k) scan(k, s->found + k, &s->incomplete);
}

int detach(void) {
    if (attached && (!bs->disconnect || bs->disconnect(attached, image, 0) || attached)) return 0;
    selected = MENU;
    port = 0;
    return 1;
}

const char *begin(enum source kind, struct trial *t) {
    static struct binding driver = {
        .supported = supports, .start = start, .stop = stop, .version = 0x10};
    if (kind <= MENU || kind >= SOURCES || selected != MENU) return "Reset the source first.";
    unsigned n, partial = 0;
    void *device = scan(kind, &n, &partial);
    if (partial) return "Incomplete list. Press R to rescan.";
    if (!n) return "Unavailable. Try another source or rescan.";
    if (kind <= USB_RAW && n != 1) return "Multiple matches. Leave one connected.";
    forget(t);
    schema = &t->layout;
    selected = kind;
    __atomic_store_n(&lost, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&head, __atomic_load_n(&tail, __ATOMIC_ACQUIRE), __ATOMIC_RELEASE);
    if (kind >= SIMPLE) {
        struct pointer *p = interface(bs, 0, ids[kind]);
        if (p && p->read && (kind == SIMPLE || p->range)) {
            port = p;
            schema->count = 3;
            schema->bytes = 5;
            for (unsigned i = 0; i < 2; ++i)
                schema->field[i] = (struct field){16 * i, 16, kind == SIMPLE, kind == SIMPLE};
            schema->field[2] = (struct field){32, 1, 0, 0};
            return 0;
        }
    } else if (bs->install && bs->connect && bs->open && bs->release && bs->disconnect) {
        if (!driver.handle) {
            driver.image = driver.handle = image;
            if (bs->install(&driver.handle, &binding_id, 0, &driver)) driver.handle = 0;
        }
        if (driver.handle) {
            void *drivers[] = {image, 0};
            requested = device;
            bs->connect(device, drivers, 0, 0);
            requested = 0;
            if (attached) return 0;
        }
    }
    selected = MENU;
    return "Source busy or unsupported. No driver displaced.";
}

int valid(void) {
    if (selected == MENU || !port || __atomic_load_n(&lost, __ATOMIC_ACQUIRE)) return 0;
    if (selected >= SIMPLE) return interface(bs, 0, ids[selected]) == port;
    return attached != 0;
}

static int scale(u64 value, u64 lo, u64 hi) {
    if (hi <= lo || value < lo || value > hi || hi - lo > 0xffffffff) return -1;
    return (value - lo) * 4095 / (hi - lo);
}

static int firmware(struct packet *pkt) {
    struct pointer *p = port;
    struct relative r;
    struct absolute a;
    u64 status = p->read(p, selected == SIMPLE ? (void *)&r : (void *)&a);
    if (status == 0x8000000000000006ULL) return 0; /* EFI_NOT_READY */
    if (status) return -1;
    int x, y, down;
    if (selected == ABSOLUTE) {
        const struct extent *e = p->range;
        if (!e) return -1;
        x = scale(a.x, e->x, e->end_x);
        y = scale(a.y, e->y, e->end_y);
        if (x < 0 || y < 0) return -1;
        down = a.buttons & 1;
    } else {
        if (r.x < -32768 || r.x > 32767 || r.y < -32768 || r.y > 32767) return -1;
        x = r.x;
        y = r.y;
        down = !!r.left;
    }
    pkt->bytes = 5;
    pkt->data[0] = x;
    pkt->data[1] = (u16)x >> 8;
    pkt->data[2] = y;
    pkt->data[3] = (u16)y >> 8;
    pkt->data[4] = down;
    return 1;
}

int receive(struct packet *pkt) {
    if (!valid()) return -1;
    if (selected >= SIMPLE) return firmware(pkt);
    unsigned pos = __atomic_load_n(&head, __ATOMIC_RELAXED);
    if (pos == __atomic_load_n(&tail, __ATOMIC_ACQUIRE)) return 0;
    pkt->bytes = entries[pos].bytes;
    for (unsigned i = 0; i < pkt->bytes; ++i) pkt->data[i] = entries[pos].data[i];
    __atomic_store_n(&head, (pos + 1) % QUEUE, __ATOMIC_RELEASE);
    if (!schema->bytes && selected == USB_RAW && !boot_fields(schema, pkt->bytes)) return -1;
    if (!valid()) return -1;
    return 1;
}
