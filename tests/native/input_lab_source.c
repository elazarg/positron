/* Check the firmware boundary independently of a guest or any hardware. */
#include <assert.h>
#include <string.h>
#include "source.c"

static struct extent extent = {20, 10, 0, 120, 210, 0};
static struct pointer pointer;
static int hidden;
static unsigned reads;
static u64 firmware_status;
static struct absolute location = {120, 10, 0, 1};

static u64 read_state(struct pointer *p, void *out) {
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
    assert(dev == &pointer);
    return lookup(id, 0, p);
}

static u64 locate(u32 type, const struct guid *id, void *key, u64 *size, void **out) {
    assert(type == 2 && key == 0 && *size >= sizeof(void *));
    if (id == &simple_id || id == &absolute_id) {
        *size = sizeof(void *);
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

static void decoded(void) {
    static struct services table = {.protocol = lookup, .handle = handle, .locate = locate};
    pointer.read = read_state;
    pointer.range = &extent;
    struct trial t;
    struct survey state;
    struct packet pkt;
    setup(&table, &table);
    inspect(&state);
    assert(!state.found[TOUCH] && !state.found[USB_RAW] && !state.incomplete);
    assert(state.found[ABSOLUTE] == 1 && state.found[SIMPLE] == 1 && !reads);
    assert(begin(TOUCH, &t) && !reads);
    assert(begin(USB_RAW, &t) && !reads);
    assert(!begin(SIMPLE, &t) && !reads);
    assert(begin(ABSOLUTE, &t)); /* Cannot change mid-cue. */
    assert(receive(&pkt) == 1 && pkt.bytes == 5);
    const u8 rel[] = {33, 0, 212, 255, 1};
    assert(!memcmp(rel, pkt.data, 5));
    firmware_status = 0x8000000000000006ULL;
    assert(!receive(&pkt));
    firmware_status = UNSUPPORTED;
    assert(receive(&pkt) == -1);
    firmware_status = 0;
    assert(detach() && !begin(ABSOLUTE, &t));
    assert(receive(&pkt) == 1 && pkt.bytes == 5);
    const u8 abs[] = {255, 15, 0, 0, 1};
    assert(!memcmp(abs, pkt.data, 5));
    location.y = 211;
    assert(receive(&pkt) == -1);
    hidden = 1;
    assert(receive(&pkt) == -1 && reads == 5);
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

int main(void) {
    decoded();
    raw();
    return 0;
}
