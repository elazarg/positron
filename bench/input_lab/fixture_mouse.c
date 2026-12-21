/* Guest only. A firmware driver that can stop and restart on the same
 * interface. After restoration, physical QEMU reports must reach the pad
 * producer again. This never contributes a byte to either study kit. */
#include "driver.h"

static const struct guid binding_id = {
    0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};
static struct services *services;
static void *target;
static struct usb *running;
static u8 irq;
static struct relative data[32];
static unsigned head, tail;

static u64 event(void *p, u64 n, void *context, u32 status) {
    (void)context;
    if (!p || status || n < 3) return 0;
    unsigned pos = __atomic_load_n(&tail, __ATOMIC_RELAXED), next = (pos + 1) % 32;
    if (next == __atomic_load_n(&head, __ATOMIC_ACQUIRE)) return 0;
    const signed char *packet = p;
    data[pos] = (struct relative){packet[1], packet[2], 0, packet[0] & 1, 0};
    __atomic_store_n(&tail, next, __ATOMIC_RELEASE);
    return 0;
}
int report(struct relative *r) {
    unsigned pos = __atomic_load_n(&head, __ATOMIC_RELAXED);
    if (!running || pos == __atomic_load_n(&tail, __ATOMIC_ACQUIRE)) return 0;
    *r = data[pos];
    __atomic_store_n(&head, (pos + 1) % 32, __ATOMIC_RELEASE);
    return 1;
}
static u64 supports(struct binding *b, void *dev, void *path) {
    (void)b;
    (void)path;
    return dev && dev == target && !running ? 0 : UNSUPPORTED;
}
static u64 start(struct binding *b, void *dev, void *path) {
    if (supports(b, dev, path)) return UNSUPPORTED;
    void *io = 0;
    u64 result = services->open(dev, &usb_id, &io, b->handle, dev, 0x10);
    if (result) return result;
    struct usb *u = io;
    u8 ep[7];
    head = tail = 0;
    if (u->endpoint(u, 0, ep) || ep[3] != 3 || !(ep[2] & 128) ||
        u->interrupt(u, ep[2], 1, 8, ep[4], event, 0)) {
        services->release(dev, &usb_id, b->handle, dev);
        return UNSUPPORTED;
    }
    irq = ep[2];
    running = u;
    return 0;
}
static u64 stop(struct binding *b, void *dev, u64 n, void **children) {
    (void)children;
    if (dev != target || n || !running || running->interrupt(running, irq, 0, 0, 0, 0, 0))
        return UNSUPPORTED;
    running = 0;
    return services->release(dev, &usb_id, b->handle, dev);
}

int boot_mouse(struct services *bs, void *image) {
    static struct binding driver = {
        .supported = supports, .start = start, .stop = stop, .version = 0x10};
    void *list[32], *order[] = {image, 0};
    unsigned partial = 0, count = handles(bs, &usb_id, list, 32, &partial);
    if (partial) return 0;
    for (unsigned i = 0; i < count; ++i) {
        struct usb *u = interface(bs, list[i], &usb_id);
        u8 face[9];
        if (!u || u->interface(u, face) || face[5] != 3 || face[6] != 1 || face[7] != 2) continue;
        if (target) return 0;
        target = list[i];
    }
    services = bs;
    driver.image = driver.handle = image;
    if (!target || bs->install(&driver.handle, &binding_id, 0, &driver)) return 0;
    bs->connect(target, order, 0, 0);
    return running != 0;
}
