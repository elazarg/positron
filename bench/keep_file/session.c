/* A signed file session returns to its caller. The separate QEMU-only
 * build can also end the session by handing off the boot device. */
#include "../keep_media/journal.h"
#include "driver.h"

#ifndef LEAVE_PROMPT
#define LEAVE_PROMPT "Return to dashboard?    D  Leave    Esc  Cancel"
#endif
#define STORE_NAME "POSNOTE.BIN"
#define SELECT_HINT "F2  Select POSNOTE.BIN on boot USB"
static int ending, leave, discard, store_stale, locked, resumed, selected;

#ifdef POWER_OPTION
#include POWER_OPTION
static const char *end_hint(void) { return request_off.detached ? 0 : "Esc Back  F10 End"; }
static int in_menu(int mode) { return mode && !request_off.detached; }
#else
static const char *end_hint(void) { return "Esc  Dashboard"; }
static int in_menu(int mode) { return mode; }
#endif
static const char *end_status(void) {
#ifdef ACTIVE_NOTE
    if (retry_sync)
        return "USB not confirmed    /    F5  Retry last sync    /    Then F4 for new edits";
#endif
#ifdef POWER_OPTION
    if (ending >= POWER) return power_text();
#endif
    if (ending)
        return discard ? "Unsaved work    /    D  Discard and leave    Esc  Cancel"
                       : LEAVE_PROMPT;
    if (locked) return "Incomplete history    /    Read only";
#ifdef ACTIVE_NOTE
    if (synced) return "USB sync checked    /    F10  End session";
#endif
    if (resumed && transport_ready()) {
        if (!selected) return "Read only    /    " SELECT_HINT;
        return "POSNOTE.BIN selected    /    F4  Checkpoint    F2  Cancel";
    }
    return 0;
}

static int end_key(struct key k, int visible, const struct workspace *w, const struct note *draft) {
#ifdef POWER_OPTION
    if (request_off.detached) return k.scan >= 12 && k.scan != 16;
    if (power_key(k, visible, w, draft)) return 1;
#else
    (void)draft;
#endif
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

/* The boot-file editor is keyboard only. */
static void cancel_press(void) {}
static void paint_pointer(void) {}
#include "../keep_media/editor.h"

u64 file_main(void *image, struct system *sys) {
    if (init_screen(image, sys)) return UNSUPPORTED;
#ifdef POWER_OPTION
    editor_sys = sys;
    editor_image = image;
#endif
    start_store(image, sys->bs);
    locked = book.sequence && (book.result != MATCH || book.fallback);
    resumed = !locked && book.recovered;
    worker = worker_step(&desk.draft, 0, 1);
    paint(1, 0);
    if (!shown) return UNSUPPORTED;
#ifdef ACTIVE_NOTE
    struct services *bs = sys->bs;
    if (bs->event && bs->close && bs->check && bs->set_timer &&
        bs->event(0x80000000, 0, 0, 0, &deadline))
        deadline = 0;
    void *timer = deadline;
#endif
    while (!leave) {
        u64 index;
        struct key k;
        void *event = sys->in->wait;
        if (sys->bs->wait(1, &event, &index) && sys->bs->stall) sys->bs->stall(16000);
        if (sys->in->read(sys->in, &k)) continue;
        keypress(k);
#ifdef ACTIVE_NOTE
        input_turn = serve_input;
        if (retry_sync && k.scan == 15 && shown) paint(0, 1);
        after_key(&book, k.scan, shown);
        input_turn = 0;
#endif
        if (!book.recovered) resumed = 0;
        if (!leave) paint(0, 0);
    }
#ifdef ACTIVE_NOTE
    if (timer) bs->close(timer);
#endif
    return 0;
}
