/* QEMU-only USB fixture. Ask for one exact path, never enumerate storage.
 * Neither release media nor the portable workspace include this adapter. */
#include "driver.h"
#include "journal.h"

struct medium {
    u32 id;
    u8 removable, present, partition, readonly, caching;
    u32 size, alignment;
    u64 last;
};
struct blocks {
    u64 revision;
    struct medium *media;
    void *reset;
    u64 (*read)(struct blocks *, u32, u64, u64, void *);
    u64 (*write)(struct blocks *, u32, u64, u64, const void *);
    u64 (*flush)(struct blocks *);
};
OFFSET(services, path, 184);
OFFSET(medium, size, 12);
OFFSET(medium, last, 24);
OFFSET(blocks, read, 24);
OFFSET(blocks, flush, 40);
static const struct guid block_id = {
    0x964e5b21, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static struct services *services;
static void *selected;
static u8 path[28];
static const u8 magic[] = "USBNOTE1";
static _Alignas(SECTOR) u8 witness[SECTOR];

static void *target(struct services *bs, const struct guid *kind) {
    if (!bs || !bs->path) return 0;
    u64 (*locate)(const struct guid *, u8 **, void **) = bs->path;
    u8 *p = path;
    void *handle = 0;
    if (locate(kind, &p, &handle) || p != path + 24) return 0;
    return handle;
}

#include "transport.h"

void bind_fixture(void *image, struct services *bs) {
    struct loaded *app = interface(bs, image, &loaded_id);
    const u8 *p = app && app->device ? interface(bs, app->device, &path_id) : 0;
    /* ACPI root, PCI device 6, interface zero on port 1, GPT partition.
     * Retain the firmware's root port bank, use only its second socket. */
    if (!p || p[0] != 2 || p[1] != 1 || p[2] != 12 || p[3] || little(p + 4) != 0x0a0341d0 ||
        little(p + 8) || p[12] != 1 || p[13] != 1 || p[14] != 6 || p[15] || p[16] || p[17] != 6 ||
        p[18] != 3 || p[19] != 5 || p[20] != 6 || p[21] || (p[22] != 0 && p[22] != 4) || p[23] ||
        p[24] != 4 || p[25] != 1)
        return;
    for (unsigned i = 0; i < 24; ++i)
        path[i] = p[i];
    ++path[22];
    path[24] = 127;
    path[25] = 255;
    path[26] = 4;
    selected = target(bs, &usb_id);
    struct usb *usb = selected ? interface(bs, selected, &usb_id) : 0;
    u8 d[18];
    if (!usb || !usb->descriptor || usb->descriptor(usb, d) || d[0] != 18 || d[1] != 1 ||
        d[8] != 0xf4 || d[9] != 0x46 || d[10] != 1 || d[11])
        return;
    services = bs;
    if (direct_usb) {
        claim(image);
        if (claimed && !live) stop(&driver, selected, 0, 0);
        return;
    }
    /* OVMF may have attached mass storage only to the boot handle. */
    if (target(bs, &block_id) != selected && bs->connect) bs->connect(selected, 0, 0, 0);
}

static struct blocks *acquire(u32 *id) {
    if (!services || target(services, &block_id) != selected) return 0;
    struct blocks *b = interface(services, selected, &block_id);
    const struct medium *m = b ? b->media : 0;
    if (!m || !m->removable || !m->present || m->partition || m->readonly || m->size != SECTOR ||
        m->last != 2047 || m->alignment > SECTOR || (m->alignment && SECTOR % m->alignment) ||
        !b->read || !b->write || !b->flush)
        return 0;
    *id = m->id;
    if (b->read(b, *id, 0, SECTOR, witness)) return 0;
    return b;
}

static int identity(void) {
    for (unsigned i = 0; i < SECTOR; ++i) {
        u8 expected = i < 8 ? magic[i] : i < 24 ? trial_id[i - 8] : 0;
        if (witness[i] != expected) return 0;
    }
    return 1;
}

int transport_ready(void) { return !direct_usb || live; }

static int identified(void) {
    if (!command(0x28, 0, witness, SECTOR)) return 0;
    if (identity()) return 1;
    /* A new volume on this attachment has no grant. Drop the binding. */
    if (claimed) stop(&driver, selected, 0, 0);
    return 0;
}

static int region(unsigned s) { return s == FIRST || s == SECOND || s == REVISION; }

/* No background requests. The last command must finish before release.
 * A failed close leaves the binding stopped and blocks the firmware call. */
int finish_usb(void) {
    return direct_usb && identified() && command(0x35, 0, 0, 0) &&
           !stop(&driver, selected, 0, 0);
}

int read_slot(unsigned sector, void *data) {
    u32 id;
    if (!region(sector)) return 0;
    if (direct_usb) return identified() && command(0x28, sector, data, SECTOR * SECTORS);
    struct blocks *b = acquire(&id);
    return b && identity() && !b->read(b, id, sector, SECTOR * SECTORS, data);
}

int write_slot(unsigned sector, const void *data) {
    /* Commit the tail with the digest last. Check the header again between
     * writes. The firmware control must also retain the same MediaId. */
    const unsigned prefix = SECTOR * (SECTORS - 1);
    u32 id;
    if (!region(sector)) return 0;
    if (direct_usb)
        return identified() && command(0x35, 0, 0, 0) &&
               command(0x2a, sector, (void *)data, prefix) && command(0x35, 0, 0, 0) &&
               identified() && command(0x2a, sector + SECTORS - 1, (u8 *)data + prefix, SECTOR) &&
               command(0x35, 0, 0, 0);
    struct blocks *b = acquire(&id);
    u32 again;
    return b && identity() && !b->write(b, id, sector, prefix, data) && !b->flush(b) &&
           acquire(&again) == b && again == id && identity() &&
           !b->write(b, id, sector + SECTORS - 1, SECTOR, (const u8 *)data + prefix) &&
           !b->flush(b);
}
