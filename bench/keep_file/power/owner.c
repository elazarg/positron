/* Single-use power-off helper. Only the measured virtual boot USB may
 * change owners. The editor never calls the selector after this handoff. */
#include "driver.h"
#include "../../../tools/boot_cycle/path.h"
#include "../source.h"
#include "device.h"
#include "handoff.h"

static const struct ticket *select_boot(struct services *bs, const struct loaded *editor) {
    if (!editor || !editor->device || !editor->parent || !editor->options ||
        ((u64)editor->options & 7) || editor->options_size != sizeof(struct ticket))
        return 0;
    const struct ticket *t = editor->options;
    if (!allowed(t) || !t->path || t->path_size != 70 || empty(t->binding, 32)) return 0;
    const struct loaded *parent = interface(bs, editor->parent, &loaded_id);
    if (!parent || parent->device != editor->device) return 0;
    const u8 *p = interface(bs, editor->device, &path_id);
    struct ticket actual;
    if (!boot_partition(&actual, p, t->path_size) || t->path_size != actual.path_size ||
        !same(t->path, p, actual.path_size) || t->disk != actual.disk ||
        t->port != actual.port || t->sectors != actual.sectors || !fixture_device(&actual))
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
    struct link previous;
    return synchronize(bs, image, t, job, &previous) ? 0 : UNSUPPORTED;
}
