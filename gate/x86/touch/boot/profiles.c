/* Optional handoff policy. Never part of the portable-only image.
 * Match actual USB topology below the exact PCI function, not a DMI name
 * or just the vendor ID. The native driver repeats its own checks. */
#include "driver.h"

static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};

static unsigned path_prefix(const u8 *path) {
    unsigned n = 0;
    if (!path) return 0;
    while (n <= 508) {
        unsigned len = path[n + 2] + 256 * path[n + 3];
        if (len < 4 || len > 512 - n) return 0;
        if (path[n] == 127) return path[n + 1] == 255 && len == 4 ? n : 0;
        n += len;
    }
    return 0;
}

static unsigned radio_product(struct services *bs, void *device, const u8 *parent, unsigned len,
                              unsigned *port) {
    const u8 *path = interface(bs, device, &path_id);
    if (!len || path_prefix(path) != len + 6) return 0;
    for (unsigned j = 0; j < len; ++j)
        if (parent[j] != path[j]) return 0;
    path += len;
    if (path[0] != 3 || path[1] != 5 || path[2] != 6 || path[3] || path[5]) return 0;
    struct usb *u = interface(bs, device, &usb_id);
    u8 d[18], f[9];
    if (!u || !u->descriptor || u->descriptor(u, d) || d[0] != 18 || d[1] != 1 || d[8] != 0x87 ||
        d[9] != 0x80 || !u->interface || u->interface(u, f) || f[0] != 9 || f[1] != 4 || f[2] ||
        f[3] || f[5] != 0xe0 || f[6] != 1 || f[7] != 1)
        return 0;
    *port = 1 + path[4];
    return d[10] + 256 * d[11];
}

static int native_profile(struct system *s, const struct machine *m) {
    const struct display *screen = &m->screen;
    if (!m->keyboard || !m->random || !screen->direct || !screen->gop || !screen->gop->mode ||
        !screen->gop->mode->info || screen->width != 1920 ||
        (screen->height != 1080 && screen->height != 1200) || (screen->gop->mode->base & 7) ||
        (screen->gop->mode->info->stride & 1))
        return 0;
    struct services *bs = s->bs;
    static void *list[512];
    unsigned partial = 0, n = handles(bs, &pci_id, list, 512, &partial);
    void *host = 0;
    u32 id[3];
    for (unsigned i = 0; i < n; ++i) {
        struct pci *p = list[i] ? interface(bs, list[i], &pci_id) : 0;
        u64 seg, bus, dev, fn;
        if (!p || !p->location || p->location(p, &seg, &bus, &dev, &fn)) continue;
        if (seg || bus || dev != 20 || fn) continue;
        if (host || !p->read || p->read(p, 2, 0, 3, id) || id[2] >> 8 != 0x0c0330) return 0;
        host = list[i];
    }
    if (!host) return 0;
    const u8 *path = interface(bs, host, &path_id);
    unsigned length = path_prefix(path);
    n = handles(bs, &usb_id, list, 512, &partial);
    unsigned found = 0, selected = 0;
    for (unsigned i = 0; i < n; ++i) {
        unsigned port = 0;
        if (!list[i]) continue;
        unsigned product = radio_product(bs, list[i], path, length, &port);
        int modeled = id[0] == 0x000d1b36;
        int thinkpad = product == 0x0033 && port == 10 && (id[0] == 0x7e7d8086 || modeled);
        int predator = product == 0x0aaa && port == 14 && screen->height == 1080 &&
                       (id[0] == 0xa36d8086 || modeled);
        if (thinkpad || predator) {
            selected = product;
            ++found;
        }
    }
    return !partial && found == 1 ? selected : 0;
}

/* Probing the package only identifies the hardware. Recheck it on a
 * separate invocation before entering the existing signed selector. */
struct system_table;
u64 efi_main(void *, struct system_table *);

u64 pack_main(void *image, struct system *s) {
    struct request *r = request(image, s);
    if (!r || !r->machine || (r->operation != PROBE && r->operation != SWITCH))
        return UNSUPPORTED;
    int product = native_profile(s, r->machine);
    if (!product) {
        r->result = INCOMPATIBLE;
        return 0;
    }
    if (r->operation == SWITCH) return efi_main(image, (struct system_table *)s);
    const char *name = product == 0x0033 ? "ThinkPad" : "Predator";
    const char *services = product == 0x0033 ? "Bluetooth operator link"
                                            : "Bluetooth operator link, touchpad and USB mouse";
    for (unsigned i = 0; i < sizeof(r->hardware) - 1 && name[i]; ++i)
        r->hardware[i] = name[i];
    for (unsigned i = 0; i < sizeof(r->support) - 1 && services[i]; ++i)
        r->support[i] = services[i];
    r->result = PRESENT;
    return 0;
}
