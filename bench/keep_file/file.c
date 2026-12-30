/* Only a signed trial's own boot volume, one existing file and three records.
 * Reopen and compare all bytes on the handle used for each bounded write. */
#include "driver.h"
#include "../keep_media/journal.h"
#include "../../tools/boot_cycle/path.h"

struct file {
    u64 revision;
    u64 (*open)(struct file *, struct file **, const u16 *, u64, u64);
    u64 (*close)(struct file *);
    void *remove;
    u64 (*read)(struct file *, u64 *, void *);
    u64 (*write)(struct file *, u64 *, const void *);
    void *position;
    u64 (*seek)(struct file *, u64);
    u64 (*info)(struct file *, const struct guid *, u64 *, void *);
    void *set;
    u64 (*flush)(struct file *);
};
struct volume {
    u64 revision;
    u64 (*open)(struct volume *, struct file **);
};
struct info {
    u64 size, length, allocated;
    u8 timestamps[48];
    u64 attributes;
    u16 name[256];
};
OFFSET(file, read, 32);
OFFSET(file, write, 40);
OFFSET(file, seek, 56);
OFFSET(file, info, 64);
OFFSET(file, flush, 80);
OFFSET(info, name, 80);
static const struct guid fs_id = {
    0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid info_id = {
    0x09576e92, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const u16 name[] = u"\\POSNOTE.BIN";
enum { SIZE = 128 * 1024, LENGTH = SECTORS * SECTOR };
static u8 expected[SIZE], seen[SIZE];
static void *device;
static struct services *services;
static int live;
void (*input_turn)(int before);
const unsigned direct_usb = 0;

static struct file *open_note(int writing) {
    struct volume *v = interface(services, device, &fs_id);
    struct file *root = 0, *f = 0;
    if (!v || !v->open || v->open(v, &root) || !root || !root->close) return 0;
    u64 status = root->open ? root->open(root, &f, name, writing ? 3 : 1, 0) : UNSUPPORTED;
    u64 closed = root->close(root);
    if (status || !f || !f->close) return 0;
    if (!closed && f->info && f->read && f->seek && (!writing || (f->write && f->flush))) return f;
    f->close(f);
    return 0;
}

static int inspect(struct file *f) {
    struct info info;
    u64 n = sizeof(info);
    if (f->info(f, &info_id, &n, &info) || n < 80 + sizeof(name) - 2 || n > sizeof(info) ||
        info.size != n || info.length != SIZE || info.allocated < SIZE ||
        (info.attributes & ~32ULL) ||
        !same((u8 *)info.name, (const u8 *)(name + 1), sizeof(name) - 2))
        return 0;
    n = SIZE;
    return !f->seek(f, 0) && !f->read(f, &n, seen) && n == SIZE;
}

static int region(u32 s) { return s == FIRST || s == SECOND || s == REVISION; }

static int initial(const u8 *binding) {
    struct file *f = open_note(0);
    if (!f) return 0;
    int ok = inspect(f);
    if (f->close(f) || !ok) return 0;
    for (u32 at = 0; at < SIZE; at += SECTOR) {
        if (!at || at == SIZE - SECTOR) {
            const u8 *p = seen + at;
            if (!same(p, (const u8 *)(at ? "POSEND01" : "POSNOTE1"), 8) ||
                !same(p + 8, trial_id, 16) || !same(p + 24, binding, 32) ||
                !empty(p + 56, SECTOR - 56))
                return 0;
        } else if (region(at / SECTOR))
            at += LENGTH - SECTOR;
        else if (!empty(seen + at, SECTOR))
            return 0;
    }
    copy(expected, seen, SIZE);
    return 1;
}

void bind_fixture(void *image, struct services *bs) {
    live = 0;
    struct loaded *app = image ? interface(bs, image, &loaded_id) : 0;
    if (!app || !app->device || !app->parent || !app->options || ((u64)app->options & 7) ||
        app->options_size != sizeof(struct ticket))
        return;
    const struct ticket *t = app->options;
    if (t->magic != TICKET_MAGIC || t->kind != TRIAL_BOOT || t->slot || t->sequence != 3 ||
        !t->path || empty(t->binding, 32))
        return;
    struct loaded *parent = interface(bs, app->parent, &loaded_id);
    const u8 *p = interface(bs, app->device, &path_id);
    struct ticket found;
    if (!parent || parent->device != app->device || !boot_partition(&found, p, t->path_size) ||
        found.disk != t->disk || found.port != t->port || found.sectors != t->sectors ||
        found.path_size != t->path_size || !same(p, t->path, found.path_size))
        return;
    device = app->device;
    services = bs;
    live = initial(t->binding);
}

/* Retire the binding on any mismatch, short transfer or firmware warning.
 * Nothing that can service a key runs with an open file handle. */
static int transfer(unsigned at, const u8 *data, unsigned size) {
    if (!live) return 0;
    if (input_turn) input_turn(1);
    struct file *f = open_note(size != 0);
    int ok = f && inspect(f) && same(seen, expected, SIZE);
    if (ok && size) {
        u64 n = size;
        ok = !f->seek(f, at) && !f->write(f, &n, data) && n == size && !f->flush(f);
    }
    if (f && f->close(f)) ok = 0;
    if (!ok)
        live = 0;
    else if (size)
        copy(expected + at, data, size);
    if (input_turn) input_turn(0);
    return live;
}

int read_slot(unsigned sector, void *data) {
    if (!region(sector) || !transfer(0, 0, 0)) return 0;
    copy(data, seen + sector * SECTOR, LENGTH);
    return 1;
}

int write_slot(unsigned sector, const void *data) {
    unsigned at = sector * SECTOR, prefix = LENGTH - SECTOR;
    return region(sector) && transfer(at, data, prefix) &&
           transfer(at + prefix, (const u8 *)data + prefix, SECTOR);
}

int transport_ready(void) { return live; }
int probe_available(void) { return 0; }
int begin_probe(void) { return 0; }
int end_probe(int accept) {
    (void)accept;
    return 0;
}
