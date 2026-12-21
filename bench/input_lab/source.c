/* One source per attempt. Firmware pointer services are already decoded
 * and may combine devices. Only an identified HID collection or an
 * unclaimed USB boot mouse can supply a raw trial. */
#include "access.h"

static const struct guid hid_id = {
    0x3ea93936, 0x6bf4, 0x49d6, {0xaa, 0x50, 0xd9, 0xf5, 0xb9, 0xad, 0x8c, 0xff}};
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
static owner_fn describe_owner;
static void *image, *attached, *requested, *port;
static enum source selected;
static struct layout *schema;
static u8 endpoint, polling, maximum;
static int prefer_sync;
/* A one-use request made while no USB mouse was present. Only normal
 * driver binding is allowed here. Never detach another driver on arrival. */
static unsigned waiting;
struct diagnostic diagnostic;
struct candidate {
    void *handle;
    struct pointer *service;
    int seen, x, y;
};
static struct candidate candidates[32];
static unsigned services, locked;

static void clear_diagnostic(void) {
    volatile u8 *p = (volatile u8 *)&diagnostic;
    for (unsigned i = 0; i < sizeof(diagnostic); ++i) p[i] = 0;
}
static int note(const char *step, u64 status, u32 detail) {
    diagnostic.step = step;
    diagnostic.status = status;
    diagnostic.detail = detail;
    return 0;
}
enum { QUEUE = 128 };
static struct packet entries[QUEUE];
static unsigned head, tail, lost, callback_error;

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
    if (error) {
        __atomic_store_n(&callback_error, error, __ATOMIC_RELEASE);
        invalidate();
    } else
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

/* Listen in the current protocol. These are anonymous bytes. There is
 * no reason to switch the device into boot mode just to infer fields. */
static int listen(struct usb *u) {
    u8 face[9], ep[7];
    if (!mouse(u, face) || !u->endpoint) return note("USB INTERFACE", 0, 0);
    u64 status = u->endpoint(u, 0, ep);
    if (status) return note("USB ENDPOINT", status, 0);
    if (ep[0] != 7 || ep[1] != 5 || (ep[2] & 0xf0) != 0x80 || !(ep[2] & 15) || (ep[3] & 3) != 3 ||
        ep[4] < 3 || ep[4] > MAX_PACKET || ep[5] || !ep[6])
        return note("USB FORMAT", 0, ep[4] + 256 * ep[5]);
    endpoint = ep[2];
    maximum = ep[4];
    if (prefer_sync && u->transfer[0]) {
        polling = 1;
        note("MOUSE POLLING", 0, endpoint);
        return 1;
    }
    status = u->interrupt ? u->interrupt(u, endpoint, 1, 8, maximum, interrupt, 0) : UNSUPPORTED;
    polling = !!status;
    note(polling      ? "SYNC AFTER ASYNC"
         : borrowed() ? "MOUSE CALLBACK"
                      : "USB ASYNC",
         status, endpoint);
    if (polling && !u->transfer[0]) return note("USB ASYNC FAILED", status, endpoint);
    return 1;
}

static u64 supports(struct binding *d, void *device, void *path) {
    (void)d;
    (void)path;
    if (!device || attached) return UNSUPPORTED;
    if (device == requested) return 0;
    if (!__atomic_load_n(&waiting, __ATOMIC_ACQUIRE) || selected != USB_RAW) return UNSUPPORTED;
    struct usb *u = interface(bs, device, &usb_id);
    u8 face[9];
    return mouse(u, face) && standalone(bs, device, u) ? 0 : UNSUPPORTED;
}

static u64 start(struct binding *d, void *device, void *path) {
    if (supports(d, device, path)) return UNSUPPORTED;
    int new_mouse = device != requested;
    if (new_mouse && !__atomic_exchange_n(&waiting, 0, __ATOMIC_ACQ_REL)) return UNSUPPORTED;
    /* No exclusive opens. Even after a handoff, another claimant wins. */
    void *io = 0;
    u64 status = bs->open(device, ids[selected], &io, d->handle, device, 0x10);
    if (status) {
        note("OPEN BY DRIVER", status, 0);
        return status;
    }
    struct hid *h = io;
    int active;
    if (selected == USB_RAW)
        active = (!new_mouse || standalone(bs, device, io)) && listen(io);
    else if (!touch(h, schema))
        active = note("HID DESCRIPTOR", 0, 0);
    else {
        status = h->listen(h, input, schema);
        note("HID CALLBACK", status, 0);
        active = !status;
    }
    if (active) {
        port = io;
        attached = device;
        if (new_mouse) {
            diagnostic.step = polling ? "PLUG POLLING" : "PLUG CALLBACK";
            diagnostic.ownership = "NEW MOUSE";
            diagnostic.denied = 0;
        }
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
        u64 status = selected == TOUCH ? h->cancel(h, input)
                     : polling         ? 0
                                       : u->interrupt(u, endpoint, 0, 0, 0, 0, 0);
        if (status) return status;
        port = 0;
    }
    u64 status = bs->release(device, ids[selected], d->handle, device);
    if (!status) attached = 0;
    return status;
}

void setup(struct services *host, void *owner, owner_fn query) {
    describe_owner = query;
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
        if (kind >= SIMPLE && selected == MENU) {
            struct pointer *p = io;
            if (!p->read || (kind == ABSOLUTE && !p->range)) continue;
            if (*count >= 32) {
                *partial = 1;
                break;
            }
            candidates[*count] = (struct candidate){list[i], p, 0, 0, 0};
        }
        device = list[i];
        ++*count;
    }
    return device;
}

void inspect(struct survey *s) {
    static void *list[256];
    clear_diagnostic();
    s->incomplete = 0;
    /* Count only. A bus endpoint alone cannot identify a touchpad. */
    s->i2c = handles(bs, &i2c_id, list, 256, &s->incomplete);
    s->candidates = handles(bs, &hid_id, list, 256, &s->incomplete);
    for (unsigned k = TOUCH; k < SOURCES; ++k) scan(k, s->found + k, &s->incomplete);
}

int detach(void) {
    __atomic_store_n(&waiting, 0, __ATOMIC_RELEASE);
    cancel_offer();
    handback = UNCHANGED_OWNER;
    if (attached && (!bs->disconnect || bs->disconnect(attached, image, 0) || attached)) return 0;
    handback = return_mouse(bs);
    selected = MENU;
    port = 0;
    return 1;
}

static struct binding driver = {
    .supported = supports, .start = start, .stop = stop, .version = 0x10000};

static int install(void) {
    if (!bs->install || !bs->connect || !bs->open || !bs->release || !bs->disconnect)
        return note("NO BINDING API", UNSUPPORTED, 0);
    if (driver.handle) return 1;
    driver.image = driver.handle = image;
    u64 status = bs->install(&driver.handle, &binding_id, 0, &driver);
    if (!status) return 1;
    driver.handle = 0;
    return note("INSTALL BINDING", status, 0);
}

static void prepare(enum source kind, struct layout *layout) {
    schema = layout;
    selected = kind;
    __atomic_store_n(&callback_error, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&lost, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&head, __atomic_load_n(&tail, __ATOMIC_ACQUIRE), __ATOMIC_RELEASE);
}

/* W registers for the next ordinary connection. Complete enumeration
 * before arming and require one matching handle afterward. The source
 * cannot follow a replacement or mix reports from multiple mice. */
static const char *arm(struct layout *layout) {
    if (selected != MENU || attached || borrowed()) return "Press R first.";
    cancel_offer();
    clear_diagnostic();
    unsigned n, partial = 0;
    scan(USB_RAW, &n, &partial);
    if (partial || n) {
        diagnostic.denied = partial ? 3 : 2;
        note("CHECK UNPLUG", 0, n);
        return "Unplug the USB mouse, then press R and W.";
    }
    if (!install()) return "Driver binding unavailable.";
    /* Request asynchronous delivery on insertion. Some hosts accept a
     * binding but reject the first synchronous interrupt transfer. Keep
     * polling as the fallback when registration itself is unavailable. */
    prefer_sync = 0;
    prepare(USB_RAW, layout);
    diagnostic.denied = 5;
    note("WAIT FOR PLUG", 0, 0);
    __atomic_store_n(&waiting, 1, __ATOMIC_RELEASE);
    return 0;
}

static int arrived(unsigned *n, const char **error) {
    unsigned partial = 0;
    void *device = scan(USB_RAW, n, &partial);
    *error = 0;
    if (!partial && !*n && __atomic_load_n(&waiting, __ATOMIC_ACQUIRE)) return 0;
    if (!partial && *n == 1 && device && !attached && __atomic_load_n(&waiting, __ATOMIC_ACQUIRE)) {
        /* Some firmware publishes USB I/O without trying every binding. */
        void *drivers[] = {image, 0};
        bs->connect(device, drivers, 0, 0);
    }
    __atomic_store_n(&waiting, 0, __ATOMIC_RELEASE);
    if (!partial && *n == 1 && device && device == attached && valid() &&
        interface(bs, device, &usb_id) == port)
        return 1;
    if (partial || *n != 1) {
        diagnostic.denied = partial ? 3 : *n ? 2 : 1;
        note("PLUG INVENTORY", 0, *n);
        *error = "Plug in just one USB mouse. R to rescan.";
    } else {
        diagnostic.denied = 0;
        diagnostic.ownership = describe_owner(bs, device, &usb_id);
        *error = "Could not start the new mouse. T shows details.";
        if (!attached && !__atomic_load_n(&lost, __ATOMIC_ACQUIRE)) {
            struct usb *u = interface(bs, device, &usb_id);
            if (!standalone(bs, device, u))
                note("NOT STANDALONE", 0, 0);
            else if (!diagnostic.status)
                note("PLUG UNAVAILABLE", 0, 0);
            else if (diagnostic.status == 0x800000000000000fULL)
                *error = offer_mouse(bs, device, image, &diagnostic);
        } else
            note("MOUSE CHANGED", 0, 0);
    }
    if (attached && !detach()) *error = "Mouse release failed. Restart the PC.";
    if (!attached) selected = MENU;
    return -1;
}

static const char *open_source(enum source kind, struct layout *layout, int mode) {
    if (kind <= MENU || kind >= SOURCES || selected != MENU) return "Reset the source first.";
    if (!mode) cancel_offer();
    handback = UNCHANGED_OWNER;
    prefer_sync = mode == 1;
    clear_diagnostic();
    unsigned n, partial = 0;
    void *device = scan(kind, &n, &partial);
    diagnostic.denied = partial ? 3 : !n ? 1 : kind <= USB_RAW && n != 1 ? 2 : 0;
    if (partial) return "Incomplete list. Press R to rescan.";
    if (!n) return "Unavailable. Try another source or rescan.";
    if (kind <= USB_RAW && n != 1) return "Multiple matches. Leave one connected.";
    prepare(kind, layout);
    if (kind >= SIMPLE) {
        services = n;
        locked = 0;
        port = 0;
        schema->count = 3;
        schema->bytes = 5;
        for (unsigned i = 0; i < 2; ++i)
            schema->field[i] = (struct field){16 * i, 16, kind == SIMPLE, kind == SIMPLE};
        schema->field[2] = (struct field){32, 1, 0, 0};
        note("SERVICES", 0, n);
        return 0;
    }
    diagnostic.ownership = describe_owner(bs, device, ids[kind]);
    if (install()) {
        void *drivers[] = {image, 0};
        if (mode && !borrow_mouse(bs, device, &diagnostic)) {
            selected = MENU;
            handback = return_mouse(bs);
            return handback == UNCONFIRMED ? "Driver return unconfirmed. Restart the PC."
                                           : "Mouse handoff declined. R to rescan.";
        }
        requested = device;
        u64 status = mode ? start(&driver, device, 0) : bs->connect(device, drivers, 0, 0);
        requested = 0;
        if (attached) return 0;
        if (!diagnostic.step) note("CONNECT CONTROLLER", status, 0);
        if (mode) {
            handback = return_mouse(bs);
            selected = MENU;
            return handback == RETURNED ? "Mouse did not start. Original driver restored."
                                        : "Mouse unavailable. Driver return unconfirmed.";
        }
        if (kind == USB_RAW && diagnostic.status == 0x800000000000000fULL) {
            selected = MENU;
            return offer_mouse(bs, device, image, &diagnostic);
        }
    }
    selected = MENU;
    return "Raw input did not start. Try 3 or 4. Press I for details.";
}

const char *begin(enum source kind, struct layout *layout) {
    return open_source(kind, layout, 0);
}

const char *handoff(struct layout *layout, int mode) {
    if (!offered() || (mode != 1 && mode != 2)) return "Choose USB mouse first.";
    const char *error = open_source(USB_RAW, layout, mode);
    cancel_offer();
    return error;
}

int valid(void) {
    if (selected == MENU || __atomic_load_n(&lost, __ATOMIC_ACQUIRE)) return 0;
    if (selected >= SIMPLE)
        return !locked || interface(bs, candidates[locked - 1].handle, ids[selected]) == port;
    return port && attached;
}

static int scale(u64 value, u64 lo, u64 hi) {
    if (hi <= lo || value < lo || value > hi || hi - lo > 0xffffffff) return -1;
    return (value - lo) * 4095 / (hi - lo);
}

static int read_pointer(struct candidate *c, struct packet *pkt) {
    struct pointer *p = c->service;
    if (interface(bs, c->handle, ids[selected]) != p) return -1;
    /* Some firmware polls an input only on a wait notification. */
    typedef u64 (*check_fn)(void *);
    if (p->wait && bs->check) {
        ((check_fn)bs->check)(p->wait);
        if (interface(bs, c->handle, ids[selected]) != p) return -1;
    }
    struct relative r;
    struct absolute a;
    u64 status = p->read(p, selected == SIMPLE ? (void *)&r : (void *)&a);
    if (status == 0x8000000000000006ULL) {
        ++diagnostic.waiting;
        return 0;
    } /* EFI_NOT_READY */
    if (status) {
        note("GET STATE", status, 0);
        return -1;
    }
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
    if (!locked && selected == ABSOLUTE && !c->seen) {
        c->seen = 1;
        c->x = x;
        c->y = y;
        ++diagnostic.still;
        return 0;
    }
    if (!locked && !down) {
        if (selected == SIMPLE ? !x && !y : c->x == x && c->y == y) {
            ++diagnostic.still;
            return 0;
        }
    }
    pkt->bytes = 5;
    pkt->data[0] = x;
    pkt->data[1] = (u16)x >> 8;
    pkt->data[2] = y;
    pkt->data[3] = (u16)y >> 8;
    pkt->data[4] = down;
    return 1;
}

/* An idle console service can precede a real device. Lock on the first
 * movement or button, and never switch services mid-attempt. */
static int firmware(struct packet *pkt) {
    if (locked) {
        int status = read_pointer(candidates + locked - 1, pkt);
        if (status < 0) ++diagnostic.errors;
        return status;
    }
    unsigned failures = 0;
    for (unsigned i = 0; i < services; ++i) {
        int status = read_pointer(candidates + i, pkt);
        if (status < 0) {
            ++failures;
            ++diagnostic.errors;
        }
        if (status <= 0) continue;
        port = candidates[i].service;
        locked = i + 1;
        note("SERVICE", 0, locked);
        return 1;
    }
    return failures == services ? -1 : 0;
}

typedef u64 (*sync_fn)(struct usb *, u8, void *, u64 *, u64, u32 *);
OFFSET(usb, transfer, 24);

static int sample(struct packet *pkt) {
    struct usb *u = port;
    sync_fn read = (sync_fn)u->transfer[0];
    u64 n = maximum;
    u32 result = 0;
    u64 status = read(u, endpoint, pkt->data, &n, prefer_sync ? 20 : 4, &result);
    if (status == 0x8000000000000012ULL || (status && (result == 0x40 || result == 0x10))) {
        ++diagnostic.waiting;
        return 0;
    }
    if (status || result || !n || n > maximum || !valid()) {
        note("USB READ", status, result);
        return -1;
    }
    pkt->bytes = n;
    return 1;
}

int receive(struct packet *pkt) {
    if (!valid()) {
        unsigned error = __atomic_load_n(&callback_error, __ATOMIC_ACQUIRE);
        if (error) note("USB CALLBACK", 0, error);
        return -1;
    }
    if (selected >= SIMPLE) return firmware(pkt);
    if (selected == USB_RAW && polling) {
        int status = sample(pkt);
        if (status <= 0) return status;
    } else {
        unsigned pos = __atomic_load_n(&head, __ATOMIC_RELAXED);
        if (pos == __atomic_load_n(&tail, __ATOMIC_ACQUIRE)) return 0;
        pkt->bytes = entries[pos].bytes;
        for (unsigned i = 0; i < pkt->bytes; ++i) pkt->data[i] = entries[pos].data[i];
        __atomic_store_n(&head, (pos + 1) % QUEUE, __ATOMIC_RELEASE);
    }
    if (!schema->bytes && selected == USB_RAW && !boot_fields(schema, pkt->bytes)) {
        note("USB LENGTH", 0, pkt->bytes);
        return -1;
    }
    if (!valid()) return -1;
    return 1;
}

static int finish(void) {
    typedef u64 (*remove_fn)(void *, const struct guid *, void *);
    remove_fn remove = (remove_fn)bs->other_handle[1];
    if (!detach()) return 0;
    if (driver.handle && (!remove || remove(driver.handle, &binding_id, &driver))) return 0;
    driver.handle = 0;
    describe_owner = 0;
    return 1;
}

u64 source_main(void *self, struct system *system) {
    static const struct access api = {&diagnostic, &handback, inspect, begin, offered,
                                      handoff,     borrowed,  receive, valid, detach,
                                      finish,      arm,       arrived};
    if (!self || !system || !system->bs || bs) return UNSUPPORTED;
    struct loaded *child = interface(system->bs, self, &loaded_id);
    if (!child || !child->parent || !child->device ||
        child->options_size != sizeof(struct access_request) || ((u64)child->options & 7))
        return UNSUPPORTED;
    struct access_request *r = child->options;
    if (!r || r->abi != ACCESS_ABI || !r->query || r->result) return UNSUPPORTED;
    setup(system->bs, self, r->query);
    r->result = &api;
    return 0;
}
