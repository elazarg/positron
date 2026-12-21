/* EFI_USB_IO_PROTOCOL for one free Bluetooth interface. Firmware keeps
 * ownership of xHCI, its transfer rings and every other USB function. */
#include "radio.h"
static const struct guid binding_id = {
    0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};
static struct endpoints {
    u8 in, out, irq, interval, size;
    u32 product;
} ep;
static void *target, *held;
static struct usb *device;
static int polling;
u32 usb_product;

static int identify(struct usb *u, struct endpoints *info) {
    u8 d[18], f[9];
    if (!u || !u->control || !u->bulk || !u->descriptor || !u->interface || !u->endpoint ||
        u->interface(u, f) || f[0] != 9 || f[1] != 4 || f[2] || f[3] || f[4] != 3 || f[5] != 0xe0 ||
        f[6] != 1 || f[7] != 1 || u->descriptor(u, d) || d[0] != 18 || d[1] != 1 || d[7] != 64 ||
        ((d[4] || d[5] || d[6]) && (d[4] != 0xe0 || d[5] != 1 || d[6] != 1)) ||
        word(d + 8) != 0x8087 || (word(d + 10) != 0x0aaa && word(d + 10) != 0x0033))
        return 0;
    *info = (struct endpoints){.product = word(d + 10)};
    for (unsigned i = 0; i < 3; ++i) {
        u8 e[7];
        if (u->endpoint(u, i, e) || e[0] != 7 || e[1] != 5 || !(e[2] & 15) || (e[2] & 0x70))
            return 0;
        if (e[3] == 2 && word(e + 4) == 64) {
            if (e[2] & 128)
                info->in = e[2];
            else
                info->out = e[2];
        } else if (e[3] == 3 && (e[2] & 128) && word(e + 4) >= 8 && word(e + 4) <= 64 && e[6]) {
            info->irq = e[2];
            info->size = e[4];
            info->interval = e[6];
        } else
            return 0;
    }
    return info->in && info->out && info->irq && info->in != info->irq;
}

/* The completion callback only appends. Foreground code handles all HCI
 * events, recovery and further USB calls, including timeout handling. */
enum { SLOTS = 32 };
static struct event {
    u8 size, data[64];
} events[SLOTS];
static unsigned head, tail, lost;
static u64 notify(void *data, u64 n, void *context, u32 status) {
    (void)context;
    unsigned pos = __atomic_load_n(&tail, __ATOMIC_RELAXED), next = (pos + 1) % SLOTS;
    if (status || !n || !data || n > 64 || next == __atomic_load_n(&head, __ATOMIC_ACQUIRE))
        __atomic_store_n(&lost, 1, __ATOMIC_RELEASE);
    else {
        events[pos].size = n;
        copy(events[pos].data, data, n);
        __atomic_store_n(&tail, next, __ATOMIC_RELEASE);
    }
    return 0;
}
typedef u64 (*transfer_fn)(struct usb *, u8, void *, u64 *, u64, u32 *);
OFFSET(usb, transfer, 24);
static int empty(u64 status, u32 result) {
    return status == 0x8000000000000012ULL || (status && (result == 0x40 || result == 0x10));
}
unsigned receive_interrupt(u8 *data) {
    if (!device || __atomic_load_n(&lost, __ATOMIC_ACQUIRE)) stop(0x205);
    if (polling == 1) {
        struct usb *u = device;
        u64 n = ep.size;
        u32 result = 0;
        u64 status =
            ((transfer_fn)u->transfer[0])(u, ep.irq, data, &n, observer.active ? 3 : 60, &result);
        if (u != device) stop(0x205);
        if (empty(status, result)) return 0;
        if (status || result || n > ep.size) stop(0x206);
        return n;
    }
    unsigned pos = __atomic_load_n(&head, __ATOMIC_RELAXED);
    if (pos == __atomic_load_n(&tail, __ATOMIC_ACQUIRE)) return 0;
    unsigned n = events[pos].size;
    copy(data, events[pos].data, n);
    __atomic_store_n(&head, (pos + 1) % SLOTS, __ATOMIC_RELEASE);
    return n;
}

static u64 supports(struct binding *b, void *dev, void *path) {
    (void)b;
    (void)path;
    return dev && dev == target && !held ? 0 : UNSUPPORTED;
}
static u64 start(struct binding *b, void *dev, void *path) {
    if (supports(b, dev, path)) return UNSUPPORTED;
    void *io = 0;
    u64 status = services->open(dev, &usb_id, &io, b->handle, dev, 0x10);
    if (status) return status;
    if (!identify(io, &ep)) {
        services->release(dev, &usb_id, b->handle, dev);
        return UNSUPPORTED;
    }
    usb_product = ep.product;
    held = dev;
    device = io;
    return 0;
}
static u64 detach(struct binding *b, void *dev, u64 count, void **children) {
    (void)children;
    if (!dev || dev != held || count) return UNSUPPORTED;
    if (polling == 2 && device->interrupt(device, ep.irq, 0, 0, 0, 0, 0)) return UNSUPPORTED;
    polling = 0;
    u64 status = services->release(dev, &usb_id, b->handle, dev);
    if (!status) held = device = 0;
    return status;
}
static struct binding driver = {
    .supported = supports, .start = start, .stop = detach, .version = 0x10};

void usb_install(void *image) {
    driver.image = driver.handle = image;
    if (services->install(&driver.handle, &binding_id, 0, &driver)) driver.handle = 0;
}
int usb_uninstall(void) {
    typedef u64 (*remove_fn)(void *, const struct guid *, void *);
    remove_fn remove = (remove_fn)services->other_handle[1];
    if (held || (driver.handle && (!remove || remove(driver.handle, &binding_id, &driver))))
        return 0;
    driver.handle = 0;
    return 1;
}
int present(void) {
    return device && polling;
}
int release(void) {
    return !held || (!detach(&driver, held, 0, 0) && !held);
}
const char *attach(int mode) {
    static void *devices[256];
    if (!driver.handle || !services->open || !services->release || held)
        return "BT UNAVAILABLE    B RETRY";
    phase("USB LIST", mode);
    unsigned partial = 0, n = handles(services, &usb_id, devices, 256, &partial);
    if (partial) return "BT PARTIAL LIST   B RETRY";
    struct endpoints info;
    void *only = 0;
    for (unsigned i = 0; i < n; ++i) {
        phase("USB INTERFACE", i + 1);
        if (!devices[i] || !identify(interface(services, devices[i], &usb_id), &info)) continue;
        if (only) return "BT MULTIPLE       B RETRY";
        only = devices[i];
    }
    if (!only) return "BT NO RADIO       B RETRY";
    /* Direct the binding at this handle only. Avoid asking firmware to
     * run the full controller connection sequence for an observer. */
    phase("OPEN INTERFACE", mode);
    target = only;
    u64 status = start(&driver, only, 0);
    target = 0;
    if (status || !device) return "BT BUSY           B RETRY";
    head = tail = lost = 0;
    if (mode == 1) {
        if (!device->transfer[0]) return "BT NO POLLING     A ALT";
    } else {
        phase("START EVENTS", ep.irq);
        if (!device->interrupt ||
            device->interrupt(device, ep.irq, 1, ep.interval, ep.size, notify, 0))
            return "BT NO EVENTS      B RETRY";
    }
    polling = mode;
    return 0;
}

OFFSET(usb, bulk, 8);
OFFSET(usb, interrupt, 16);
void send_control(const u8 *p, u32 n) {
    u8 request[8] = {0x20};
    put(request + 6, n);
    u32 status = 0;
    struct usb *u = device;
    if (!u || u->control(u, request, 1, 300, (void *)p, n, &status) || status || u != device)
        stop(0x201);
}
void send_bulk(const u8 *p, u32 n) {
    struct usb *u = device;
    u64 bytes = n;
    u32 status = 0;
    if (!u || ((transfer_fn)u->bulk)(u, ep.out, (void *)p, &bytes, 300, &status) || status ||
        bytes != n || u != device)
        stop(0x202);
}
unsigned receive_bulk(u8 *p, int boot) {
    struct usb *u = device;
    if (!u) stop(0x203);
    u64 n = 64;
    u32 result = 0;
    u64 status = ((transfer_fn)u->bulk)(u, ep.in, p, &n, boot ? 200 : 12, &result);
    if (u != device) stop(0x204);
    if (empty(status, result)) return 0;
    if (status || result || n > 64) stop(0x203);
    return n;
}
