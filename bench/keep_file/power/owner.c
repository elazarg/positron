/* Single-use power-off helper. Only the measured virtual boot USB may
 * change owners. The editor never calls the selector after this handoff. */
#include "driver.h"
#include "../../../tools/boot_cycle/path.h"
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

static const struct ticket *select_boot(struct services *bs, const struct loaded *editor) {
    if (!editor || !editor->device || !editor->parent || !editor->options ||
        ((u64)editor->options & 7) || editor->options_size != sizeof(struct ticket))
        return 0;
    const struct ticket *t = editor->options;
    if (t->magic != TICKET_MAGIC || t->kind != TRIAL_BOOT || t->slot || t->sequence != 3 ||
        !t->path || t->path_size != 70 || empty(t->binding, 32))
        return 0;
    const struct loaded *parent = interface(bs, editor->parent, &loaded_id);
    if (!parent || parent->device != editor->device) return 0;
    const u8 *p = interface(bs, editor->device, &path_id);
    struct ticket actual;
    if (!boot_partition(&actual, p, t->path_size) || t->path_size != actual.path_size ||
        !same(t->path, p, actual.path_size) || t->disk != actual.disk ||
        actual.disk != 0x042feb41 || t->port != actual.port || t->sectors != actual.sectors ||
        actual.sectors != 77824 || number(p) != 0x000c0102 || number(p + 4) != 0x0a0341d0 ||
        number(p + 8) || number(p + 12) != 0x00060101 || p[16] || p[17] != 20 || actual.port != 1)
        return 0;
    return t;
}

u64 sync_main(void *image, struct system *sys) {
    if (!sys || !sys->bs || !image || !available(sys->runtime)) return UNSUPPORTED;
    struct services *bs = sys->bs;
    if (!bs->handle || !bs->disconnect || !bs->open || !bs->release) return UNSUPPORTED;
    const struct loaded *child = interface(bs, image, &loaded_id);
    if (!child || !child->parent || !child->options || ((u64)child->options & 7) ||
        child->options_size != sizeof(struct shutdown))
        return UNSUPPORTED;
    struct shutdown *job = child->options;
    if (job->magic != OFF_MAGIC || job->detached || job->checked || empty(job->digest, 32))
        return UNSUPPORTED;
    const struct ticket *t = select_boot(bs, interface(bs, child->parent, &loaded_id));
    if (!t) return UNSUPPORTED;
    u32 n = t->path_size - 46;
    void *h = target(bs, &usb_id, t->path, n);
    if (!h || h != target(bs, &block_id, t->path, n) || !model(interface(bs, h, &usb_id)))
        return UNSUPPORTED;
    void *agent = owner(bs, h);
    if (!agent || agent == image) return UNSUPPORTED;
    struct ticket binding = *t;
    binding.path = 0;
    job->detached = 1;
    void *block = 0;
    if (bs->disconnect(h, agent, 0) || bs->handle(h, &block_id, &block) != UNSUPPORTED)
        return UNSUPPORTED;
    /* BY_DRIVER refuses a newly arrived owner. EXCLUSIVE would ask firmware
     * to disconnect it, which we did not authorize. */
    void *io = 0;
    if (bs->open(h, &usb_id, &io, image, h, 0x10)) return UNSUPPORTED;
    drive = io;
    int ok = model(drive) && ready() && verify(&binding, job->digest) && command(0x35, 0, 0) &&
             verify(&binding, job->digest);
    if (bs->release(h, &usb_id, image, h) || !ok) return UNSUPPORTED;
    job->checked = 1;
    return 0;
}
