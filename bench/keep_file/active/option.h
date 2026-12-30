int can_restart(void *);
#include "../power/keys.h"

static const char *power_text(void) {
    static const char *const message[] = {
        [POWER] = "USB boot unverified    /    P  Power off    Esc  Cancel",
        [RESTART] = "Sync USB?    R  Restart    P  Power off    Esc  Cancel",
        [UNSAVED] = DIRTY_HINT,
        [CANNOT] = NEED_HINT,
        [USB_REFUSED] = "USB check failed    /    Request cancelled    /    Esc  Back",
        [USB_UNCERTAIN] =
            "USB not confirmed    /    Session in RAM    /    No restart or power off",
        [RETURNED] = RETURN_HINT,
        [ROUTE_LOST] = "Restart cancelled    /    USB boot unverified    /    Session in RAM",
    };
    return ending >= POWER && ending <= ROUTE_LOST ? message[ending] : 0;
}

int sync_file(void *);
extern int retry_sync;
static unsigned generation;
static int synced;

static int end_storage(const struct workspace *w, const struct note *draft, int restart) {
    struct reset_table *rt = editor_sys->runtime;
    if (restart && !can_restart(editor_image)) return POWER;
    synced = 0;
    if (!available(rt) || !check_store(w, draft)) return USB_REFUSED;
    request_off.detached = 1;
    if (!sync_file(editor_image) || editor_sys->runtime != rt || !available(rt))
        return USB_UNCERTAIN;
    if (restart && !can_restart(editor_image)) return ROUTE_LOST;
    rt->reset(restart ? 0 : 2, 0, 0, 0);
    return RETURNED;
}

/* Run after the editor has checked a complete generation. An unrelated
 * edit never triggers I/O. During the handoff only the draft can change. */
static void after_key(const struct workspace *w, unsigned scan, int visible) {
    if (request_off.detached) {
        if (!retry_sync || scan != 15 || !visible) return;
    } else {
        if (w->dirty || w->checking || w->save_failed || !transport_ready() ||
            generation != w->sequence)
            synced = 0;
        if (scan < 13 || scan > 15 || w->recovered || generation == w->sequence ||
            w->result != MATCH || w->issue_error || w->checking || w->save_failed ||
            !transport_ready())
            return;
    }
    if (!sync_file(editor_image)) {
        request_off.detached = 1;
        ending = USB_UNCERTAIN;
        return;
    }
    request_off.detached = ending = 0;
    generation = w->sequence;
    synced = !w->dirty;
}
