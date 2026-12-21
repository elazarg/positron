/* Check the firmware boundary independently of a guest or any hardware. */
#include <assert.h>
#include <string.h>
#include "source.c"

static struct extent extent = {20, 10, 0, 120, 210, 0};
static struct pointer pointer, quiet;
static int silent_calls, multiple, checks;
static int hidden;
static unsigned reads;
static u64 firmware_status;
static struct absolute location = {120, 10, 0, 1};

static u64 read_state(struct pointer *p, void *out) {
    if (p == &quiet) {
        ++silent_calls;
        return 0x8000000000000006ULL;
    }
    assert(p == &pointer);
    ++reads;
    if (selected == SIMPLE)
        *(struct relative *)out = (struct relative){33, -44, 0, 1, 0};
    else
        *(struct absolute *)out = location;
    return firmware_status;
}

static u64 lookup(const struct guid *id, void *reg, void **p) {
    assert(!reg);
    if (hidden || (id != &simple_id && id != &absolute_id)) return UNSUPPORTED;
    *p = &pointer;
    return 0;
}

static u64 handle(void *dev, const struct guid *id, void **p) {
    if (dev == &quiet) {
        *p = dev;
        return 0;
    }
    assert(dev == &pointer);
    return lookup(id, 0, p);
}

static u64 locate(u32 type, const struct guid *id, void *key, u64 *size, void **out) {
    assert(type == 2 && key == 0 && *size >= sizeof(void *));
    if (id == &simple_id || id == &absolute_id) {
        *size = sizeof(void *);
        if (multiple) {
            *out++ = &quiet;
            *size += sizeof(void *);
        }
        *out = &pointer;
        return 0;
    }
    return 0x800000000000000eULL;
}

static u8 iface[9] = {9, 4, 0, 0, 1, 3, 1, 2, 0};
static u64 get_iface(struct usb *u, u8 *out) {
    (void)u;
    memcpy(out, iface, sizeof(iface));
    return 0;
}

static u64 check_wait(void *event) {
    assert(event == &quiet);
    ++checks;
    return 0x8000000000000006ULL;
}

static void decoded(void) {
    static struct services table = {.protocol = lookup, .handle = handle, .locate = locate};
    pointer.read = read_state;
    pointer.range = &extent;
    struct trial t = {0};
    struct survey state;
    struct packet pkt;
    setup(&table, &table, owner);
    inspect(&state);
    assert(!state.found[TOUCH] && !state.found[USB_RAW] && !state.incomplete);
    assert(state.found[ABSOLUTE] == 1 && state.found[SIMPLE] == 1 && !reads);
    assert(begin(TOUCH, &t.layout) && !reads);
    assert(begin(USB_RAW, &t.layout) && !reads);
    assert(!begin(SIMPLE, &t.layout) && !reads);
    assert(begin(ABSOLUTE, &t.layout)); /* Cannot change mid-cue. */
    assert(receive(&pkt) == 1 && pkt.bytes == 5);
    const u8 rel[] = {33, 0, 212, 255, 1};
    assert(!memcmp(rel, pkt.data, 5));
    firmware_status = 0x8000000000000006ULL;
    assert(!receive(&pkt));
    assert(diagnostic.waiting == 1);
    firmware_status = UNSUPPORTED;
    assert(receive(&pkt) == -1);
    firmware_status = 0;
    assert(detach() && !begin(ABSOLUTE, &t.layout));
    assert(!receive(&pkt));
    assert(receive(&pkt) == 1 && pkt.bytes == 5);
    assert(diagnostic.still == 1);
    const u8 abs[] = {255, 15, 0, 0, 1};
    assert(!memcmp(abs, pkt.data, 5));
    location.y = 211;
    assert(receive(&pkt) == -1);
    hidden = 1;
    assert(receive(&pkt) == -1 && reads == 6);
    assert(detach());
    multiple = 1;
    hidden = 0;
    quiet.read = read_state;
    quiet.wait = &quiet;
    table.check = check_wait;
    assert(!begin(SIMPLE, &t.layout));
    assert(receive(&pkt) == 1 && locked == 2 && silent_calls == 1 && checks == 1);
    assert(receive(&pkt) == 1 && silent_calls == 1);
    hidden = 1;
    assert(receive(&pkt) == -1 && silent_calls == 1);
    assert(detach());
}

static void raw(void) {
    struct layout l = {.id = 9, .bytes = 3};
    struct packet pkt;
    selected = TOUCH;
    port = attached = &l;
    schema = &l;
    u8 data[] = {4, 3, 2, 1};
    input(sizeof(data), data, &l);
    assert(!receive(&pkt)); /* independent report ID */
    data[0] = 9;
    input(sizeof(data), data, &l);
    assert(receive(&pkt) == 1 && pkt.bytes == 3 && !memcmp(data + 1, pkt.data, 3));
    assert(!receive(&pkt));
    input(1, data, &l);
    assert(receive(&pkt) == -1);
    lost = 0;
    for (unsigned i = 0; i < QUEUE; ++i) input(sizeof(data), data, &l);
    assert(receive(&pkt) == -1); /* overrun cancels all pending edges */
    head = tail;
    lost = 0;
    interrupt(data, sizeof(data), 0, 1);
    assert(receive(&pkt) == -1);
    lost = 0;
    interrupt(data, MAX_PACKET + 1, 0, 0);
    assert(receive(&pkt) == -1);
    lost = 0;
    selected = USB_RAW;
    l.bytes = 0;
    interrupt(data, sizeof(data), 0, 0);
    assert(receive(&pkt) == 1 && l.bytes == 4 && l.count == 36);
    struct usb u = {.interface = get_iface};
    u8 face[9];
    assert(mouse(&u, face));
    iface[7] = 1;
    assert(!mouse(&u, face)); /* boot keyboard */
    iface[7] = 2;
    iface[5] = 8;
    assert(!mouse(&u, face)); /* storage */
}

static u64 endpoint_info(struct usb *u, u8 n, u8 *out) {
    assert(u && n == 0);
    const u8 ep[] = {7, 5, 0x81, 3, 8, 0, 10};
    memcpy(out, ep, sizeof(ep));
    return 0;
}

static u32 reply;
static u64 sync_read(struct usb *u, u8 ep, void *out, u64 *n, u64 ms, u32 *result) {
    assert(u && ep == 0x81 && *n == 8 && ms == 4);
    if (reply) {
        *result = reply;
        return UNSUPPORTED;
    }
    *n = 4;
    memcpy(out, "abcd", 4);
    return 0;
}

static void synchronous(void) {
    iface[5] = 3;
    struct usb u = {.interface = get_iface, .endpoint = endpoint_info};
    assert(!listen(&u) && !strcmp(diagnostic.step, "USB ASYNC FAILED"));
    u.transfer[0] = sync_read;
    assert(listen(&u) && polling);
    selected = USB_RAW;
    port = attached = &u;
    struct layout l = {0};
    schema = &l;
    struct packet p;
    reply = 0x10;
    assert(!receive(&p) && !l.bytes);
    reply = 0x40;
    assert(!receive(&p) && !l.bytes);
    reply = 0;
    assert(receive(&p) == 1 && l.bytes == 4 && !memcmp(p.data, "abcd", 4));
    reply = 4;
    assert(receive(&p) < 0 && !strcmp(diagnostic.step, "USB READ") && diagnostic.detail == 4);
}

int main(void) {
    decoded();
    raw();
    synchronous();
    return 0;
}
