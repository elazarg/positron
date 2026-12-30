#include "../power/prompt.h"

int sync_file(void *);
static unsigned generation;
static int synced;

static int end_storage(const struct workspace *w, const struct note *draft) {
    struct reset_table *rt = editor_sys->runtime;
    synced = 0;
    if (!available(rt) || !check_store(w, draft)) return USB_REFUSED;
    request_off.detached = 1;
    if (!sync_file(editor_image) || !available(rt)) return USB_UNCERTAIN;
    rt->reset(2, 0, 0, 0);
    return RETURNED;
}

/* Run after the editor has checked a complete generation. An unrelated
 * edit never triggers I/O. During the handoff only the draft can change. */
static void after_key(const struct workspace *w, unsigned scan) {
    if (request_off.detached) return;
    if (w->dirty || w->checking || w->save_failed || !transport_ready() ||
        generation != w->sequence)
        synced = 0;
    if (scan < 13 || scan > 15) return;
    if (w->recovered || generation == w->sequence || w->result != MATCH || w->issue_error ||
        w->checking || w->save_failed || !transport_ready())
        return;
    if (!sync_file(editor_image)) {
        request_off.detached = 1;
        ending = USB_UNCERTAIN;
        return;
    }
    generation = w->sequence;
    synced = !w->dirty;
}
