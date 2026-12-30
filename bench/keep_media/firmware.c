/* Firmware control. Never link the direct USB transport into this image. */
#include "device.h"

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
OFFSET(medium, size, 12);
OFFSET(medium, last, 24);
OFFSET(blocks, read, 24);
OFFSET(blocks, flush, 40);
static void bind_device(void *image) {
    (void)image;
    struct services *bs = services;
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

int transport_ready(void) { return 1; }
int probe_available(void) { return 0; }
int begin_probe(void) { return 0; }
int end_probe(int accept) {
    (void)accept;
    return 0;
}
int finish_usb(void) { return 0; }

int read_slot(unsigned sector, void *data) {
    if (!region(sector)) return 0;
    u32 id;
    struct blocks *b = acquire(&id);
    return b && identity() && !b->read(b, id, sector, SECTOR * SECTORS, data);
}

int write_slot(unsigned sector, const void *data) {
    if (!region(sector)) return 0;
    const unsigned prefix = SECTOR * (SECTORS - 1);
    u32 id;
    struct blocks *b = acquire(&id);
    u32 again;
    return b && identity() && !b->write(b, id, sector, prefix, data) && !b->flush(b) &&
           acquire(&again) == b && again == id && identity() &&
           !b->write(b, id, sector + SECTORS - 1, SECTOR, (const u8 *)data + prefix) &&
           !b->flush(b);
}
