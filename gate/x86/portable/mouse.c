/* Some firmware provides a console pointer with no underlying driver.
 * Offer one unclaimed HID pointer. Leave drivers, hubs, keyboards and
 * disk interfaces alone. No port reset or controller ownership change. */
#include "driver.h"
#include "hid.h"

enum { QUEUE = 32, EFI_USB_ERR_STALL = 2 };
static struct relative events[QUEUE];
static unsigned head, tail, lost, changed, fault;
static struct services *services;
static struct usb *running;
static void *attached, *requested;
static u8 endpoint, number, original, switched, packet, subscribed, wait_up;
static struct hid_pointer layout;

/* Delivery only invalidates the snapshot. Discovery and binding happen
 * in the application loop after firmware finishes installing the device. */
static void added(void *event, void *context) {
    (void)event;
    (void)context;
    __atomic_store_n(&changed, 1, __ATOMIC_RELEASE);
}

void watch_usb(struct services *bs) {
    void *event = 0, *registration = 0;
    if (!bs->notify || !bs->event || !bs->close) return;
    /* EVT_NOTIFY_SIGNAL, TPL_CALLBACK. Lifetime is the local session. */
    if (bs->event(0x200, 8, added, 0, &event) || !event) return;
    if (bs->notify(&usb_id, event, &registration)) bs->close(event);
}

int usb_changed(void) { return __atomic_exchange_n(&changed, 0, __ATOMIC_ACQ_REL); }

/* Firmware calls at a higher TPL. Publish whole reports, including button
 * edges, and never call the UI or use a firmware service in the callback. */
static u64 received(void *data, u64 n, void *context, u32 error) {
    (void)context;
    if (error) {
        if (!__atomic_fetch_or(&fault, error, __ATOMIC_ACQ_REL))
            __atomic_store_n(&lost, 1, __ATOMIC_RELEASE);
        return 0;
    }
    if (!n || __atomic_load_n(&fault, __ATOMIC_ACQUIRE)) return 0;
    struct relative event = {0};
    if (!data || (layout.bytes ? !hid_sample(&layout, data, n, &event) : n < 3)) {
        __atomic_store_n(&lost, 1, __ATOMIC_RELEASE);
        return 0;
    }
    unsigned pos = __atomic_load_n(&tail, __ATOMIC_RELAXED), next = (pos + 1) % QUEUE;
    if (next == __atomic_load_n(&head, __ATOMIC_ACQUIRE)) {
        __atomic_store_n(&lost, 1, __ATOMIC_RELEASE);
        return 0;
    }
    const signed char *p = data;
    if (!layout.bytes) event = (struct relative){p[1], p[2], 0, p[0] & 1, 0};
    events[pos] = event;
    __atomic_store_n(&tail, next, __ATOMIC_RELEASE);
    return 0;
}

static void discard(void) {
    __atomic_store_n(&head, __atomic_load_n(&tail, __ATOMIC_ACQUIRE), __ATOMIC_RELEASE);
}

/* Keep ownership until firmware acknowledges cancellation. A failed clear
 * or resubmission leaves the interface claimed but idle for the next R. */
static int resume(void) {
    if (!running || !endpoint) return 0;
    if (subscribed) {
        if (!__atomic_load_n(&fault, __ATOMIC_ACQUIRE)) return 1;
        if (running->interrupt(running, endpoint, 0, 0, 0, 0, 0)) return 0;
        subscribed = 0;
    }
    if (__atomic_load_n(&fault, __ATOMIC_ACQUIRE) & EFI_USB_ERR_STALL) {
        u8 clear[8] = {2, 1, 0, 0, endpoint}; /* CLEAR_FEATURE(ENDPOINT_HALT) */
        u32 status = 0;
        if (running->control(running, clear, 2, 100, 0, 0, &status) || status) return 0;
    }
    __atomic_store_n(&fault, 0, __ATOMIC_RELEASE);
    discard();
    wait_up = 1;
    if (running->interrupt(running, endpoint, 1, 8, packet, received, 0)) return 0;
    subscribed = 1;
    return 1;
}

int report(struct relative *out) {
    if (__atomic_exchange_n(&lost, 0, __ATOMIC_ACQ_REL)) {
        /* An edge may be missing. Cancel the gesture without clicking. */
        discard();
        if (__atomic_load_n(&fault, __ATOMIC_ACQUIRE) && !resume())
            __atomic_store_n(&changed, 1, __ATOMIC_RELEASE);
        return -1;
    }
    unsigned pos = __atomic_load_n(&head, __ATOMIC_RELAXED);
    if (pos == __atomic_load_n(&tail, __ATOMIC_ACQUIRE)) return 0;
    *out = events[pos];
    __atomic_store_n(&head, (pos + 1) % QUEUE, __ATOMIC_RELEASE);
    if (wait_up) {
        wait_up = out->left;
        out->left = 0;
    }
    return layout.bytes ? USB_POSITION : 1;
}

static int set_protocol(struct usb *u, u8 number, u8 mode) {
    u8 request[8] = {0x21, 11, mode, 0, number, 0, 0, 0};
    u32 status = 0;
    return !u->control(u, request, 2, 100, 0, 0, &status) && !status;
}

/* Find the HID report length for this interface only. Large, incomplete or
 * unfamiliar descriptors cannot opt a device into absolute input. */
static int descriptor(struct usb *u, unsigned type, u8 *out, unsigned n) {
    u8 configuration = type == 2;
    u8 request[8] = {configuration ? 0x80 : 0x81, 6, 0, type, configuration ? 0 : number,
                     0, n, n >> 8};
    u32 status = 0;
    for (unsigned i = 0; i < n; ++i) out[i] = 0;
    return !u->control(u, request, 0, 100, out, n, &status) && !status;
}

static int absolute_layout(struct usb *u, unsigned packet) {
    u8 b[512];
    typedef u64 (*config_fn)(struct usb *, u8 *);
    u8 active[9];
    if (!u->config || ((config_fn)u->config)(u, active) || active[0] != 9 || active[1] != 2)
        return 0;
    unsigned n = active[2] + 256 * active[3], match = 0;
    if (n < 9 || n > sizeof(b) || !descriptor(u, 2, b, n) ||
        b[0] != 9 || b[1] != 2 || b[5] != active[5] || n != b[2] + 256u * b[3])
        return 0;
    for (unsigned i = 9; i + 2 <= n; i += b[i]) {
        unsigned len = b[i];
        if (len < 2 || len > n - i) break;
        if (b[i + 1] == 4) match = len == 9 && b[i + 2] == number && !b[i + 3] && b[i + 5] == 3;
        if (match && b[i + 1] == 0x21 && len >= 9 && b[i + 5] && b[i + 6] == 0x22) {
            unsigned bytes = b[i + 7] + 256 * b[i + 8];
            return bytes && bytes <= sizeof(b) && descriptor(u, 0x22, b, bytes) &&
                   hid_layout(&layout, b, bytes, packet);
        }
    }
    return 0;
}

static int listen(struct usb *u, const u8 *face) {
    u8 ep[7], protocol = 255;
    number = face[2];
    if (!u->endpoint || !u->control || !u->interrupt || u->endpoint(u, 0, ep) || ep[0] != 7 ||
        ep[1] != 5 || (ep[2] & 0xf0) != 0x80 || !(ep[2] & 15) || (ep[3] & 3) != 3 || ep[4] < 3 ||
        ep[4] > 64 || ep[5] || !ep[6])
        return 0;
    layout.bytes = switched = 0;
    int absolute = absolute_layout(u, ep[4]);
    if (face[6] == 1) {
        u8 request[8] = {0xa1, 3, 0, 0, number, 0, 1, 0};
        u32 status = 0;
        if (u->control(u, request, 0, 100, &protocol, 1, &status) || status || protocol > 1)
            return 0;
        original = protocol;
        if (protocol != absolute) {
            if (!set_protocol(u, number, absolute)) return 0;
            switched = 1;
        }
    } else if (!absolute) return 0;
    __atomic_store_n(&fault, 0, __ATOMIC_RELEASE);
    if (!u->interrupt(u, ep[2], 1, 8, ep[4], received, 0)) {
        endpoint = ep[2];
        packet = ep[4];
        subscribed = 1;
        wait_up = 0;
        return 1;
    }
    if (switched) set_protocol(u, number, original);
    return 0;
}

/* Publish a real driver binding so the firmware can ask us to stop before
 * removing the interface. A bare BY_DRIVER open can pin a dead handle. */
static const struct guid binding_id = {
    0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};

static int pointer_interface(struct usb *u, u8 *face) {
    return u && u->interface && !u->interface(u, face) && face[0] == 9 && face[1] == 4 &&
           !face[3] && face[4] == 1 && face[5] == 3 &&
           ((face[6] == 1 && face[7] == 2) || (!face[6] && !face[7]));
}

static u64 supports(struct binding *driver, void *device, void *path) {
    (void)driver;
    (void)path;
    return device && device == requested && !attached ? 0 : UNSUPPORTED;
}

static u64 start(struct binding *driver, void *device, void *path) {
    if (supports(driver, device, path)) return UNSUPPORTED;
    void *claimed = 0;
    u8 face[9];
    /* BY_DRIVER, never EXCLUSIVE. An existing binding wins. */
    u64 status = services->open(device, &usb_id, &claimed, driver->handle, device, 0x10);
    if (status) return status;
    if (pointer_interface(claimed, face) && listen(claimed, face)) {
        running = claimed;
        attached = device;
        return 0;
    }
    services->release(device, &usb_id, driver->handle, device);
    return UNSUPPORTED;
}

static u64 stop(struct binding *driver, void *device, u64 count, void **children) {
    (void)children;
    if (!device || device != attached || count) return UNSUPPORTED;
    if (subscribed) {
        u64 status = running->interrupt(running, endpoint, 0, 0, 0, 0, 0);
        if (status) return status;
        subscribed = 0;
    }
    if (endpoint) {
        endpoint = 0;
        __atomic_store_n(&fault, 0, __ATOMIC_RELEASE);
        if (switched) set_protocol(running, number, original);
    }
    u64 status = services->release(device, &usb_id, driver->handle, device);
    if (status) return status;
    running = 0;
    attached = 0;
    __atomic_store_n(&lost, 1, __ATOMIC_RELEASE);
    __atomic_store_n(&changed, 1, __ATOMIC_RELEASE);
    return 0;
}

int boot_mouse(struct services *bs, void *image) {
    static struct binding driver = {
        .supported = supports, .start = start, .stop = stop, .version = 0x10};
    discard();
    if (!bs->install || !bs->connect || !bs->open || !bs->release) return 0;
    void *list[128];
    unsigned partial = 0, n = handles(bs, &usb_id, list, 128, &partial);
    for (unsigned i = 0; i < n; ++i) {
        void *device = list[i];
        if (!device) continue;
        if (attached) {
            if (device == attached) return resume();
            continue;
        }
        u8 face[9];
        if (!pointer_interface(interface(bs, device, &usb_id), face)) continue;
        if (!services) {
            driver.image = driver.handle = image;
            if (bs->install(&driver.handle, &binding_id, 0, &driver)) return 0;
            services = bs;
        }
        void *drivers[] = {image, 0};
        requested = device;
        bs->connect(device, drivers, 0, 0);
        requested = 0;
        if (attached) return 1;
    }
    return 0;
}

static struct services *host;
static void *owner;

static int bind_mouse(void) {
    if (!boot_mouse(host, owner)) return 0;
    return layout.bytes ? USB_POSITION : 1;
}

static int stop_mouse(void) {
    return !attached ||
           (host->disconnect && !host->disconnect(attached, owner, 0) && !attached);
}

u64 mouse_main(void *image, struct system *s) {
    struct request *r = request(image, s);
    if (!r || r->operation != MOUSE || owner) return UNSUPPORTED;
    owner = image;
    host = s->bs;
    watch_usb(host);
    r->mouse = (struct mouse_api){bind_mouse, usb_changed, report, stop_mouse};
    r->result = PRESENT;
    return 0;
}
