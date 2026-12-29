/* Give the optional mouse and profile matchers the same synthetic firmware
 * handles. Record every request to open, control or poll an interface. */
#include <assert.h>
#include <string.h>
#include "profiles.c"
#include "hid.h"

u64 efi_main(void *image, struct system_table *s) {
    assert(image && s);
    return UNSUPPORTED;
}

static u8 type[9] = {9, 4, 0, 0, 1, 3, 1, 2, 0};
static u8 device[18] = {18, 1, [8] = 0x87, 0x80, 0x33, 0};
static u8 path[] = {1, 1, 6, 0, 0, 20, 3, 5, 6, 0, 9, 0, 127, 255, 4, 0};
static u8 root[] = {1, 1, 6, 0, 0, 20, 127, 255, 4, 0};
static int reserved, fail_interrupt, no_usb;
static int fail_cancel, fail_clear;
static unsigned opens, releases, requests, listeners, cancels, clears, protocol = 1;
static interrupt_fn notify;
static u32 host_id = 0x7e7d8086;

static u64 get_interface(struct usb *u, u8 *out) {
    assert(u);
    memcpy(out, type, sizeof(type));
    return 0;
}

static u64 descriptor(struct usb *u, u8 *out) {
    assert(u);
    memcpy(out, device, sizeof(device));
    return 0;
}

static u64 endpoint(struct usb *u, u8 number, u8 *out) {
    assert(u && !number);
    const u8 ep[] = {7, 5, 0x81, 3, 8, 0, 8};
    memcpy(out, ep, sizeof(ep));
    return 0;
}

/* An invented numbered report. Button 1 and seven padding bits precede
 * two packed signed 12-bit fields in Y,X order, with range -1024..1023. */
static u8 layout[] = {
    5, 1, 9, 2, 0xa1, 1, 0x85, 7, 5, 9, 9, 1, 0x15, 0, 0x25, 1,
    0x75, 1, 0x95, 1, 0x81, 2, 0x75, 7, 0x81, 1,
    5, 1, 9, 0x31, 9, 0x30, 0x16, 0, 0xfc, 0x26, 0xff, 3,
    0x75, 12, 0x95, 2, 0x81, 2, 0xc0};
static u8 config[] = {
    9, 2, 34, 0, 1, 1, 0, 0, 0, 9, 4, 0, 0, 1, 3, 1, 2, 0,
    9, 0x21, 0, 1, 0, 1, 0x22, sizeof(layout), 0, 7, 5, 0x81, 3, 8, 0, 8};
static u64 configuration(struct usb *u, u8 *out) {
    assert(u);
    memcpy(out, config, 9);
    return 0;
}

static u64 control(struct usb *u, u8 *request, u32 direction, u32 timeout, void *data, u64 n,
                   u32 *status) {
    assert(u && timeout && timeout <= 100);
    ++requests;
    *status = 0;
    if (request[1] == 1) {
        const u8 clear[8] = {2, 1, 0, 0, 0x81};
        assert(!notify && !memcmp(request, clear, sizeof(clear)));
        assert(direction == 2 && !n && !data);
        ++clears;
        *status = fail_clear == 2 ? 2 : 0;
        return fail_clear == 1 ? UNSUPPORTED : 0;
    }
    assert(!request[4]);
    if (request[1] == 6) {
        assert(!direction && request[6] == n && !request[7]);
        if (request[3] == 2) {
            assert(request[0] == 0x80 && n == sizeof(config));
            memcpy(data, config, n);
        } else {
            assert(request[0] == 0x81 && request[3] == 0x22 && n == sizeof(layout));
            memcpy(data, layout, n);
        }
    } else if (request[1] == 3) {
        assert(request[0] == 0xa1 && direction == 0 && n == 1);
        *(u8 *)data = protocol;
    } else {
        assert(request[0] == 0x21 && request[1] == 11 && direction == 2 && !n && !data);
        protocol = request[2];
    }
    return 0;
}

static u64 start(struct usb *u, u8 ep, u8 create, u64 interval, u64 n, interrupt_fn fn,
                 void *context) {
    if (!create) {
        assert(u && ep == 0x81 && !interval && !n && !fn && !context && notify);
        ++cancels;
        if (fail_cancel) return UNSUPPORTED;
        notify = 0;
        return 0;
    }
    assert(u && ep == 0x81 && create && interval == 8 && n == 8 && fn && !context && !notify);
    ++listeners;
    if (fail_interrupt) return UNSUPPORTED;
    notify = fn;
    return 0;
}

static u64 location(struct pci *p, u64 *segment, u64 *bus, u64 *dev, u64 *fn) {
    assert(p);
    *segment = *bus = *fn = 0;
    *dev = 20;
    return 0;
}

static u64 read_pci(struct pci *p, u32 width, u32 offset, u64 count, void *out) {
    assert(p && width == 2 && !offset && count == 3);
    u32 data[] = {host_id, 0, 0x0c033000};
    memcpy(out, data, sizeof(data));
    return 0;
}

static struct usb hid = {.control = control,
                         .interrupt = start,
                         .descriptor = descriptor,
                         .interface = get_interface,
                         .endpoint = endpoint};
static struct pci host = {.location = location, .read = read_pci};

static u64 locate(u32 method, const struct guid *id, void *key, u64 *size, void **out) {
    assert(method == 2 && !key && *size >= sizeof(*out));
    assert(id == &usb_id || id == &pci_id);
    *size = sizeof(*out);
    if (id == &usb_id && no_usb) *size = 0;
    *out = id == &usb_id ? (void *)&hid : (void *)&host;
    return 0;
}

static u64 handle(void *dev, const struct guid *id, void **out) {
    if (id == &path_id)
        *out = dev == &hid ? path : root;
    else if (id == &pci_id || id == &usb_id)
        *out = dev;
    else
        return UNSUPPORTED;
    return 0;
}

static u64 claim(void *dev, const struct guid *id, void **out, void *image, void *controller,
                 u32 mode) {
    assert(dev == &hid && id == &usb_id && image && controller == dev && mode == 0x10);
    ++opens;
    *out = dev;
    return reserved ? UNSUPPORTED : 0;
}

static u64 release(void *dev, const struct guid *id, void *image, void *controller) {
    assert(dev == &hid && id == &usb_id && image && controller == dev);
    ++releases;
    return 0;
}

static struct binding *driver;
static u64 install(void **image, const struct guid *id, u32 kind, void *binding) {
    assert(!driver && image && *image && !kind && id->a == 0x18a031ab);
    driver = binding;
    assert(driver->image == *image && driver->handle == *image);
    return 0;
}

static u64 connect(void *dev, void **images, void *path, u8 recursive) {
    assert(dev == &hid && images[0] == driver->image && !images[1] && !recursive && !path);
    assert(driver->supported(driver, &host, 0) == UNSUPPORTED);
    assert(!driver->supported(driver, dev, 0));
    return driver->start(driver, dev, 0);
}

static void (*wake)(void *, void *);
static u64 event(u32 flags, u64 level, void (*callback)(void *, void *), void *data, void **out) {
    assert(flags == 0x200 && level == 8 && callback && !data);
    wake = callback;
    *out = &wake;
    return 0;
}

static u64 registration(const struct guid *id, void *source, void **reg) {
    assert(source == &wake && id == &usb_id);
    *reg = &wake;
    return 0;
}

static u64 close_event(void *source) {
    assert(source == &wake);
    wake = 0;
    return 0;
}

static struct services bs = {.locate = locate,
                             .handle = handle,
                             .open = claim,
                             .release = release,
                             .install = install,
                             .connect = connect,
                             .event = event,
                             .notify = registration,
                             .close = close_event};

static void profiles(void) {
    struct mode_info info = {.stride = 1920};
    struct graphics_mode mode = {.info = &info};
    struct graphics g = {.mode = &mode};
    struct machine m = {.screen = {.gop = &g, .width = 1920, .height = 1200, .direct = 1},
                        .keyboard = 1,
                        .random = 1};
    struct system s = {.bs = &bs};
    assert(!native_profile(&s, &m)); /* HID is not a radio */
    type[5] = 0xe0;
    type[7] = 1;
    assert(native_profile(&s, &m));
    m.random = 0;
    assert(!native_profile(&s, &m));
    m.random = 1;
    m.keyboard = 0;
    assert(!native_profile(&s, &m));
    m.keyboard = 1;
    path[10] = 13;
    assert(!native_profile(&s, &m));
    host_id = 0xa36d8086;
    device[10] = 0xaa;
    device[11] = 0x0a;
    assert(!native_profile(&s, &m)); /* mismatched display */
    m.screen.height = 1080;
    assert(native_profile(&s, &m));
    path[5] = 21;
    assert(!native_profile(&s, &m)); /* a different parent with the same port */
    path[5] = 20;
    path[8] = 0;
    assert(!native_profile(&s, &m));
    path[8] = 6;
    host_id = 0x99998086;
    assert(!native_profile(&s, &m));
    assert(!opens && !requests && !listeners);
}

static void inventory(void) {
    struct system s = {.bs = &bs};
    struct machine m = {0};
    struct inventory f = {0};
    discover(&s, &m, &f);
    assert(!f.partial && f.count == 2);
    assert(f.card[RADIO].state == REPORTED && f.card[USB].state == REPORTED);
    assert(strstr(f.rows[0], "USB CONTROLLER") && strstr(f.rows[1], "BLUETOOTH"));
    device[0] = 0;
    host_id = 0xffffffff;
    discover(&s, &m, &f);
    assert(f.partial && !f.count && f.card[RADIO].state == UNKNOWN && f.card[USB].state == UNKNOWN);
    device[0] = 18;
    assert(!opens && !requests && !listeners);
}

static void errors(void) {
    struct relative r;
    u8 down[] = {1, 6, 1}, up[] = {0, 2, 3};
    notify(up, 3, 0, 0); /* queued release becomes unreliable */
    notify(0, 0, 0, 0x40);
    assert(notify && !cancels && listeners == 2); /* callback uses no services */
    assert(report(&r) < 0 && !report(&r));
    assert(notify && cancels == 1 && listeners == 3 && !clears && !usb_changed());
    notify(down, 3, 0, 0);
    notify(down, 3, 0, 0);
    notify(up, 3, 0, 0);
    notify(down, 3, 0, 0);
    assert(report(&r) == 1 && r.x == 6 && !r.left);
    assert(report(&r) == 1 && !r.left);
    assert(report(&r) == 1 && r.x == 2 && !r.left);
    assert(report(&r) == 1 && r.left && !report(&r));

    /* Repeated errors coalesce. Never double subscribe or release a live endpoint. */
    fail_cancel = 1;
    notify(0, 0, 0, 0x40);
    notify(0, 0, 0, 2);
    assert(report(&r) < 0 && usb_changed() && !usb_changed());
    notify(up, 3, 0, 0);
    assert(!report(&r) && !boot_mouse(&bs, &bs));
    assert(notify && !clears && listeners == 3 && releases == 1);
    fail_cancel = 0;
    fail_clear = 1;
    assert(!boot_mouse(&bs, &bs) && !notify && clears == 1);
    fail_clear = 2;
    assert(!boot_mouse(&bs, &bs) && !notify && clears == 2);
    fail_clear = 0;
    assert(boot_mouse(&bs, &bs) && notify && clears == 3 && opens == 3);

    fail_interrupt = 1;
    notify(0, 0, 0, 2);
    assert(report(&r) < 0 && !notify && clears == 4 && usb_changed());
    assert(!boot_mouse(&bs, &bs) && !report(&r) && !usb_changed());
    fail_interrupt = 0;
    assert(boot_mouse(&bs, &bs) && notify && opens == 3 && !protocol);
    notify(up, 3, 0, 0);
    assert(report(&r) == 1 && r.y == 3 && !r.left);
}

static void mouse(void) {
    watch_usb(&bs);
    assert(wake && !usb_changed());
    wake(&wake, 0);
    wake(&wake, 0);
    assert(usb_changed() && !usb_changed());
    for (unsigned i = 0; i < 4; ++i) {
        const u8 other[] = {8, 9, 0xe0, 3};
        type[5] = other[i]; /* storage, hub, Bluetooth, boot keyboard */
        assert(!boot_mouse(&bs, &bs));
    }
    type[7] = 2;
    type[4] = 2;
    assert(!boot_mouse(&bs, &bs));
    assert(!opens && !requests && !listeners);
    type[4] = 1;
    reserved = 1;
    assert(!boot_mouse(&bs, &bs));
    assert(opens == 1 && !releases && !requests && !listeners);
    reserved = 0;
    fail_interrupt = 1;
    assert(!boot_mouse(&bs, &bs));
    assert(opens == 2 && releases == 1 && listeners == 1 && protocol == 1);
    fail_interrupt = 0;
    assert(boot_mouse(&bs, &bs) && opens == 3 && !protocol && listeners == 2 && notify);
    struct relative r;
    u8 buf[] = {1, 255, 4};
    assert(!report(&r));
    notify(buf, 3, 0, 0);
    assert(report(&r) == 1 && r.x == -1 && r.y == 4 && r.left);
    notify(buf, 2, 0, 0);
    assert(report(&r) < 0 && !report(&r));
    for (unsigned i = 0; i < 80; ++i)
        notify(buf, 3, 0, 0);
    assert(report(&r) < 0 && !report(&r));
    notify(buf, 3, 0, 0);
    assert(boot_mouse(&bs, &bs) && !report(&r) && opens == 3);
    errors();
    assert(driver->supported(driver, &hid, 0) == UNSUPPORTED);
    assert(driver->stop(driver, &host, 0, 0) == UNSUPPORTED);
    fail_cancel = 1;
    assert(driver->stop(driver, &hid, 0, 0) == UNSUPPORTED && releases == 1 && notify);
    fail_cancel = 0;
    assert(!driver->stop(driver, &hid, 0, 0) && releases == 2 && !notify && protocol == 1);
    assert(usb_changed() && !usb_changed() && report(&r) < 0);
    no_usb = 1;
    assert(!boot_mouse(&bs, &bs) && opens == 3);
    no_usb = 0;
    assert(boot_mouse(&bs, &bs) && opens == 4 && notify);
    assert(!driver->stop(driver, &hid, 0, 0) && !notify && releases == 3);
}

static void tablet(void) {
    struct hid_pointer fields;
    struct relative r;
    for (unsigned i = 0; i < sizeof(layout); ++i)
        assert(!hid_layout(&fields, layout, i, 8));
    assert(!hid_layout(&fields, layout, sizeof(layout), 4));
    assert(hid_layout(&fields, layout, sizeof(layout), 8));
    assert(fields.bytes == 5 && fields.id == 7 && fields.x.offset == 20 && fields.y.offset == 8);
    u8 point[] = {7, 1, 0, 0xfc, 0x3f};
    assert(hid_sample(&fields, point, 5, &r) && r.x == 65535 && !r.y && r.left);
    point[4] = 0x40;
    assert(!hid_sample(&fields, point, 5, &r)); /* outside logical range */
    point[4] = 0x3f;
    hid.config = configuration;
    protocol = 0;
    assert(boot_mouse(&bs, &bs) && protocol == 1 && notify);
    assert(report(&r) < 0); /* cancellation from previous detach */
    notify(0, 0, 0, 0);
    notify(point, 5, 0, 0);
    assert(report(&r) == USB_POSITION && r.x == 65535 && !r.y && r.left);
    notify(0, 0, 0, 2);
    assert(report(&r) < 0 && notify && protocol == 1 && clears == 5);
    notify(point, 5, 0, 0);
    assert(report(&r) == USB_POSITION && r.x == 65535 && !r.y && !r.left);
    point[0] = 6;
    notify(point, 5, 0, 0);
    assert(report(&r) < 0 && !report(&r));
    fail_interrupt = 1;
    notify(0, 0, 0, 1);
    assert(report(&r) < 0 && !notify);
    /* A stopped transfer still owes the original protocol on detach. */
    assert(!driver->stop(driver, &hid, 0, 0) && !protocol);
    fail_interrupt = 0;
    /* Generic HID has no boot mode. No class protocol request is allowed. */
    type[6] = type[7] = 0;
    config[15] = config[16] = 0;
    unsigned before = requests;
    assert(boot_mouse(&bs, &bs) && requests == before + 2);
    assert(!driver->stop(driver, &hid, 0, 0) && requests == before + 2);
    layout[sizeof(layout) - 2] = 6; /* relative axes */
    assert(!boot_mouse(&bs, &bs) && !notify);
    layout[sizeof(layout) - 2] = 2;
    layout[3] = 6; /* keyboard application */
    assert(!boot_mouse(&bs, &bs) && !notify);
    layout[3] = 2;
    layout[31] = 0x31; /* duplicate Y */
    assert(!boot_mouse(&bs, &bs) && !notify);
    layout[31] = 0x30;
    config[11] = 1; /* descriptor belongs to another interface */
    assert(!boot_mouse(&bs, &bs) && !notify);
}

int main(void) {
    profiles();
    inventory();
    mouse();
    tablet();
}
