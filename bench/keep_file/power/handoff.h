#include "protocol.h"
#include "usb.h"
#include "verify.h"

static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid block_id = {
    0x964e5b21, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
struct entry {
    void *agent, *controller;
    u32 attributes, count;
};
OFFSET(services, pool, 64);
OFFSET(services, disconnect, 272);
OFFSET(services, maintenance, 296);
OFFSET(entry, attributes, 16);

static void *owner(struct services *bs, void *handle) {
    u64 (*info)(void *, const struct guid *, struct entry **, u64 *) = bs->maintenance[0];
    u64 (*free_pool)(void *) = bs->pool[1];
    struct entry *entries = 0;
    u64 count = 0;
    if (!info || !free_pool || info(handle, &usb_id, &entries, &count) || !entries) return 0;
    void *agent = 0;
    int ok = count <= 64;
    for (u64 i = 0; ok && i < count; ++i) {
        const struct entry *p = &entries[i];
        if (p->attributes == 0x10) {
            ok = !agent && p->controller == handle && p->agent && p->count == 1;
            agent = p->agent;
        } else if (p->attributes != 1 && p->attributes != 2 && p->attributes != 4)
            ok = 0;
    }
    return !free_pool(entries) && ok ? agent : 0;
}

static void *target(struct services *bs, const struct guid *kind, const u8 *p, u32 n) {
    u64 (*locate)(const struct guid *, u8 **, void **) = bs->path;
    u8 buffer[PATH_CAP], *at = buffer;
    copy(buffer, p, n);
    store32(buffer + n, 0x0004ff7f);
    void *handle = 0;
    if (!locate || locate(kind, &at, &handle) || at != buffer + n) return 0;
    return handle;
}

struct link {
    void *usb, *driver;
};

/* The firmware driver must have left before any Bulk-Only command.
 * The caller can offer the same driver first on reconnection. */
static int synchronize(struct services *bs, void *image, const struct ticket *t,
                       struct shutdown *job, struct link *previous) {
    u32 n = t->path_size - 46;
    void *h = target(bs, &usb_id, t->path, n);
    if (!h || h != target(bs, &block_id, t->path, n) || !model(interface(bs, h, &usb_id))) return 0;
    void *agent = owner(bs, h);
    if (!agent || agent == image) return 0;
    struct ticket binding = *t;
    binding.path = 0;
    job->detached = 1;
    void *block = 0;
    if (bs->disconnect(h, agent, 0) || bs->handle(h, &block_id, &block) != UNSUPPORTED) return 0;
    /* BY_DRIVER refuses a newly arrived owner. EXCLUSIVE would ask firmware
     * to disconnect it, which we did not authorize. */
    void *io = 0;
    if (bs->open(h, &usb_id, &io, image, h, 0x10)) return 0;
    drive = io;
    int verified = model(drive) && ready() && verify(&binding, job->digest);
    int ok = verified && command(0x35, 0, 0) && verify(&binding, job->digest);
    if (bs->release(h, &usb_id, image, h)) return 0;
    /* A caller may keep the original binding only after checking the
     * complete file and releasing our claim. No open handle survives. */
    if (verified) *previous = (struct link){h, agent};
    if (!ok) return 0;
    job->checked = 1;
    return 1;
}
