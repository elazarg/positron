/* Snapshot of what the firmware already exposes. Enumerate handles, never
 * connect a driver or reset a device to find out what it is. */
#include "platform.h"

static const struct guid graphics_id = {
    0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};
static const struct guid relative_id = {
    0x31878c87, 0x0b75, 0x11d5, {0x9a, 0x4f, 0, 0x90, 0x27, 0x3f, 0xc1, 0x4d}};
static const struct guid absolute_id = {
    0x8d59d32b, 0xc655, 0x4ae9, {0x9b, 0x15, 0xf2, 0x59, 0x04, 0x99, 0x2a, 0x43}};
const struct guid pci_id = {
    0x4cf5b200, 0x68b8, 0x4ca5, {0x9e, 0xec, 0xb2, 0x3e, 0x3f, 0x50, 2, 0x9a}};
const struct guid usb_id = {
    0x2b2f68d6, 0x0cd2, 0x44cf, {0x8e, 0x8b, 0xbb, 0xa2, 0x0b, 0x1b, 0x5b, 0x75}};

void append(struct line *s, const char *p) {
    while (*p && s->size < sizeof(s->text) - 1)
        s->text[s->size++] = *p++;
    s->text[s->size] = 0;
}

/* A nonzero width requests fixed-width hexadecimal. */
void digits(struct line *s, u64 value, unsigned width) {
    unsigned base = width ? 16 : 10, i = 20;
    char out[21];
    out[i] = 0;
    do {
        out[--i] = "0123456789ABCDEF"[value % base];
        value /= base;
    } while (i && (value || i + width > 20));
    append(s, out + i);
}

void *interface(struct services *bs, void *handle, const struct guid *id) {
    void *p = 0;
    if (handle && bs->handle && !bs->handle(handle, id, &p)) return p;
    if (!handle && bs->protocol && !bs->protocol(id, 0, &p)) return p;
    return 0;
}

unsigned handles(struct services *bs, const struct guid *id, void **out, unsigned n,
                 unsigned *partial) {
    u64 size = n * sizeof(*out);
    if (!bs->locate) {
        *partial = 1;
        return 0;
    }
    u64 status = bs->locate(2, id, 0, &size, out);
    if (status == 0x800000000000000eULL) return 0; /* EFI_NOT_FOUND */
    if (status || size > n * sizeof(*out) || size % sizeof(*out)) {
        *partial = 1;
        return 0;
    }
    return (unsigned)(size / sizeof(*out));
}

static void memory(struct services *bs, struct card *c) {
    static u64 map[32768];
    u64 size = sizeof(map), key, step, pages = 0;
    u32 version;
    describe(c, UNKNOWN, "NO SAMPLE", "No usable memory map was returned.");
    if (!bs->memory || bs->memory(&size, map, &key, &step, &version) || !size ||
        size > sizeof(map) || version != 1 || step < 40 || size % step || step % 8)
        return;
    for (u64 i = 0; i < size; i += step) {
        const u64 *entry = map + i / 8;
        if ((u32)entry[0] != 7) continue; /* EFI_CONVENTIONAL_MEMORY */
        if (entry[3] > (~0ull >> 12) - pages) return;
        pages += entry[3];
    }
    struct line amount = {0};
    digits(&amount, pages / 256, 0);
    append(&amount, " MiB FREE");
    describe(c, REPORTED, amount.text, "Free pages at the last refresh.");
}

static const char *category(u32 type) {
    switch (type >> 8) {
    case 1:
        return "STORAGE CONTROLLER";
    case 2:
        return "NETWORK CONTROLLER";
    case 3:
        return "DISPLAY CONTROLLER";
    case 4:
        return "MULTIMEDIA";
    case 6:
        return "BRIDGE";
    case 8:
        return "SYSTEM PERIPHERAL";
    case 12:
        return type == 0x0c03 ? "USB CONTROLLER" : "SERIAL BUS";
    default:
        return "PCI FUNCTION";
    }
}

static void identity(struct line *s, u32 vendor, u32 product) {
    digits(s, vendor, 4);
    append(s, ":");
    digits(s, product, 4);
}

static void pci_list(struct services *bs, struct inventory *f) {
    static void *list[512];
    unsigned n = handles(bs, &pci_id, list, 512, &f->partial);
    unsigned networks = 0;
    for (unsigned i = 0; i < n; ++i) {
        struct pci *p = list[i] ? interface(bs, list[i], &pci_id) : 0;
        u64 seg, bus, device, function;
        u32 data[3];
        if (!p || !p->location || !p->read || p->location(p, &seg, &bus, &device, &function) ||
            seg > 65535 || bus > 255 || device > 31 || function > 7 || p->read(p, 2, 0, 3, data) ||
            (data[0] & 65535) == 65535) {
            f->partial = 1;
            continue;
        }
        unsigned kind = data[2] >> 16;
        networks += kind >> 8 == 2;
        struct line row = {0};
        append(&row, "PCI  ");
        digits(&row, seg, 4);
        append(&row, ":");
        digits(&row, bus, 2);
        append(&row, ":");
        digits(&row, device, 2);
        append(&row, ".");
        digits(&row, function, 1);
        append(&row, "   ");
        identity(&row, data[0] & 65535, data[0] >> 16);
        append(&row, "   ");
        digits(&row, kind, 4);
        append(&row, "   ");
        append(&row, category(kind));
        add_device(f, row.text);
    }
    if (networks) {
        struct line count = {0};
        digits(&count, networks, 0);
        append(&count, networks == 1 ? " PCI ADAPTER" : " PCI ADAPTERS");
        describe(&f->card[NETWORK], REPORTED, count.text, "Offline. No network connection.");
    }
}

static void usb_list(struct services *bs, struct inventory *f) {
    static void *list[256];
    unsigned n = handles(bs, &usb_id, list, 256, &f->partial);
    unsigned visible = 0;
    for (unsigned i = 0; i < n; ++i) {
        struct usb *u = list[i] ? interface(bs, list[i], &usb_id) : 0;
        u8 d[18], face[9];
        if (!u || !u->descriptor || u->descriptor(u, d) || d[0] != 18 || d[1] != 1 ||
            !u->interface || u->interface(u, face) || face[0] != 9 || face[1] != 4) {
            f->partial = 1;
            continue;
        }
        ++visible;
        struct line row = {0};
        append(&row, "USB  INTERFACE ");
        digits(&row, face[2], 2);
        append(&row, "   ");
        identity(&row, d[8] + 256 * d[9], d[10] + 256 * d[11]);
        append(&row, "   ");
        digits(&row, face[5], 2);
        digits(&row, face[6], 2);
        const char *kind = "USB INTERFACE";
        if (face[5] == 3) {
            kind = "HUMAN INTERFACE";
            if (face[6] == 1 && face[7] == 1) kind = "BOOT KEYBOARD";
            if (face[6] == 1 && face[7] == 2) kind = "BOOT MOUSE";
        }
        if (face[5] == 8) kind = "MASS STORAGE";
        if (face[5] == 9) kind = "HUB";
        if (face[5] == 0xe0 && face[6] == 1 && face[7] == 1) {
            kind = "BLUETOOTH";
            describe(&f->card[RADIO], REPORTED, "USB RADIO", "Radio identified. Pairing is off.");
        }
        append(&row, "   ");
        append(&row, kind);
        add_device(f, row.text);
    }
    if (visible) {
        struct line count = {0};
        digits(&count, visible, 0);
        append(&count, visible == 1 ? " INTERFACE" : " INTERFACES");
        describe(&f->card[USB], REPORTED, count.text, "One device can expose several.");
    }
}

static void processor(struct machine *m, struct card *c) {
    u32 a, b, d, e;
    __asm__ volatile("cpuid" : "=a"(a), "=b"(b), "=c"(e), "=d"(d) : "a"(0));
    const u32 vendor[] = {b, d, e, 0};
    describe(c, WORKING, (const char *)vendor, "x86-64 running this workspace.");
    if (a >= 1) {
        __asm__ volatile("cpuid" : "=a"(a), "=b"(b), "=c"(e), "=d"(d) : "a"(1));
        m->random = (e >> 30) & 1;
    }
}

void discover(struct system *s, struct machine *m, struct inventory *f) {
    struct services *bs = s->bs;
    f->count = f->partial = 0;
    for (unsigned i = 0; i < CARDS; ++i)
        describe(f->card + i, UNKNOWN, "NOT REPORTED", "No matching firmware report.");
    processor(m, &f->card[CPU]);
    struct graphics *g = s->out_handle ? interface(bs, s->out_handle, &graphics_id) : 0;
    if (!display_mode(&m->screen, g)) display_mode(&m->screen, interface(bs, 0, &graphics_id));
    if (m->screen.gop) {
        struct line size = {0};
        digits(&size, m->screen.width, 0);
        append(&size, " x ");
        digits(&size, m->screen.height, 0);
        describe(&f->card[DISPLAY], WORKING, size.text,
                 m->screen.direct ? "Firmware framebuffer." : "Firmware graphics service.");
    } else if (s->out && s->out->show)
        describe(&f->card[DISPLAY], WORKING, "TEXT CONSOLE", "Using firmware text output.");
    m->keyboard = s->in && s->in->read;
    if (m->keyboard)
        describe(&f->card[KEYBOARD], REPORTED, "TRY A KEY", "Waiting for a keystroke.");
    m->relative = interface(bs, 0, &relative_id);
    m->absolute = interface(bs, 0, &absolute_id);
    if (m->screen.gop && ((m->relative && m->relative->read) || (m->absolute && m->absolute->read)))
        describe(&f->card[POINTER], REPORTED, "INPUT SERVICE", "No movement observed yet.");
    if (!m->screen.gop)
        describe(&f->card[POINTER], UNKNOWN, "TEXT MODE", "Use the keyboard in text mode.");
    memory(bs, &f->card[MEMORY]);
    pci_list(bs, f);
    usb_list(bs, f);
}
