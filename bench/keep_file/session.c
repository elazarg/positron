/* A one-use application returns to its caller. Never change boot variables,
 * install a driver or ask firmware to reset the computer from this session. */
#include "../keep_media/journal.h"
#include "driver.h"

#define STORE_NAME "POSNOTE.BIN"
#define SELECT_HINT "F2  Select POSNOTE.BIN on boot USB"
static int ending, leave, discard, store_stale, locked, resumed, selected;

static int in_menu(int mode) { return mode; }
static const char *end_hint(void) { return "Esc  Dashboard"; }
static const char *end_status(void) {
    if (ending)
        return discard ? "Unsaved work    /    D  Discard and leave    Esc  Cancel"
                       : "Return to dashboard?    D  Leave    Esc  Cancel";
    if (locked) return "Incomplete history    /    Read only";
    if (resumed && transport_ready()) {
        if (!selected) return "Read only    /    " SELECT_HINT;
        return "POSNOTE.BIN selected    /    F4  Checkpoint    F2  Cancel";
    }
    return 0;
}

static int end_key(struct key k, int visible, const struct workspace *w, const struct note *draft) {
    (void)draft;
    if (ending) {
        leave = visible && !k.scan && (k.code == 'd' || k.code == 'D');
        ending = 0;
        return 1;
    }
    if (locked && k.scan >= 12 && k.scan <= 15) return 1;
    if (resumed && transport_ready()) {
        if (k.scan == 12) {
            if (visible) selected = !selected;
            return 1;
        }
        if (k.scan == 14 && !selected) return 1;
    }
    if (k.scan != 23) return 0;
    ending = visible;
    discard = w->dirty || w->save_failed || w->checking || w->issue_error;
    return 1;
}

#include "../keep_media/editor.h"

u64 file_main(void *image, struct system *sys) {
    if (init_screen(image, sys)) return UNSUPPORTED;
    start_store(image, sys->bs);
    locked = book.sequence && (book.result != MATCH || book.fallback);
    resumed = !locked && book.recovered;
    worker = worker_step(&desk.draft, 0, 1);
    paint(1, 0);
    if (!shown) return UNSUPPORTED;
    while (!leave) {
        u64 index;
        struct key k;
        void *event = sys->in->wait;
        if (sys->bs->wait(1, &event, &index) && sys->bs->stall) sys->bs->stall(16000);
        if (sys->in->read(sys->in, &k)) continue;
        keypress(k);
        if (!book.recovered) resumed = 0;
        if (!leave) paint(0, 0);
    }
    return 0;
}
