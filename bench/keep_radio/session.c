/* A keyboard-only guest. No disk inventory, dashboard switch, remote
 * keystrokes or remote exit while the draft is live. */
#include "graphics.c"
#include "mailbox.h"

static struct desktop desk = {.view = NOTE};
static struct mailbox box_state = {.owner = {.worker = {local_choice}}};
static struct companion *radio;
static struct display display;
static u8 block[BLOCK];
static int leaving, dirty = 1, fresh = 1;

static void page(u32 turn, u32 pos, u8 out[FRAME]) {
    if (!turn && pos != 1) {
        /* The signed trial's identity request asks for a lab session
         * and cue. Both are absent here. No note appears in the receipt. */
        for (unsigned i = 0; i < FRAME; ++i) out[i] = 0;
        link_event(&box_state, pos == 0);
        dirty = 1;
        return;
    }
    enum keep_state before = box_state.owner.state;
    exchange_page(&box_state, turn, pos, block, out);
    if (before != box_state.owner.state || (turn && pos >= PUSH) ||
        (turn && before == SENT && box_state.sent == box_state.length))
        dirty = 1;
}

struct lines {
    const char *status, *hint;
};
static struct lines status(void) {
    const struct keep *k = &box_state.owner;
    if (leaving)
        return (struct lines){"Leave and discard this draft?",
                              "Esc again to leave. Any other key cancels."};
    if (box_state.changed)
        return (struct lines){k->state == UNCERTAIN ? "Folder changed    /    Result unknown"
                                                    : "Folder changed    /    Draft in RAM",
                              k->state == SELECTED ? "F2  Cancel selection"
                                                   : "F5  Check the original folder"};
    switch (k->state) {
    case IDLE:
        return (struct lines){"RAM only", !k->peer  ? "Waiting for a folder. F5  Check again"
                                          : k->head ? "Folder in use. F5  Check again"
                                                    : "F2  Select ThinkPad folder"};
    case SELECTED:
        return (struct lines){"ThinkPad folder selected",
                              desk.draft.size ? "F3  Keep this revision    F2  Cancel"
                                              : "Type a note first. F2  Cancel"};
    case QUEUED:
        return (struct lines){"Waiting for ThinkPad    /    Edits in RAM",
                              "F5  Check the selected folder"};
    case SENT:
        if (box_state.sent < box_state.length)
            return (struct lines){"Transfer pending    /    Edits in RAM",
                                  "Only the selected folder can request the next page"};
        return (struct lines){"Write unverified    /    Edits in RAM",
                              "Waiting for a receipt or a fresh connection"};
    case READING:
        return (struct lines){"Checking revision 1    /    Edits in RAM",
                              "Comparing the read with the confirmed text"};
    case UNCERTAIN:
        return (struct lines){"Readback unavailable    /    Result unknown",
                              "F5  Check again with the same folder"};
    case DIFFERENT:
        return (struct lines){"Conflict    /    Draft in RAM",
                              "Inspect the folder. No further writes."};
    case VERIFIED:
        return (struct lines){same_revision(&k->snapshot, desk.draft.text, desk.draft.size)
                                  ? "Current revision verified"
                                  : "Earlier revision verified  /  Current edits in RAM",
                              "ThinkPad    /    Revision 1 matched the confirmed text"};
    }
    return (struct lines){"RAM only", ""};
}

static void paint(void) {
    struct layout l = geometry(&display);
    header(&desk, l);
    notebook(&desk, l);
    rect(l.w - 214, 10, 212, 20, BG);
    label(l.w - 206, 16, AMBER, "TEST TEXT ONLY  /  UNENCRYPTED");
    const struct note *n = &box_state.owner.snapshot;
    if (n->size) {
        char confirmed[28];
        unsigned i = 0;
        while (i < n->size && i < 24 && n->text[i] >= ' ' && n->text[i] <= '~') {
            confirmed[i] = n->text[i];
            ++i;
        }
        if (i < n->size)
            for (unsigned j = 0; j < 3; ++j) confirmed[i++] = '.';
        confirmed[i] = 0;
        label(164, 57, SOFT, "CONFIRMED");
        label(232, 57, WHITE, confirmed);
    }
    rect(0, l.h - 54, l.w, 54, BG);
    struct lines message = status();
    label(16, l.h - 40, CYAN, message.status);
    label(16, l.h - 21, WHITE, message.hint);
    /* Remove the input lab's single-letter shortcuts. Those are text. */
    char name[35];
    unsigned i = 0;
    const char *p = radio->label;
    while (i + 1 < sizeof(name) && p[i] && !(p[i] == ' ' && p[i + 1] == ' ')) {
        name[i] = p[i];
        ++i;
    }
    name[i] = 0;
    label(l.w - 282, l.h - 40, box_state.online ? GREEN : SOFT,
          box_state.online ? "BT LIVE" : name);
    label(l.w - 282, l.h - 21, SOFT, radio->active ? "F6  Stop radio" : "F6  Start radio");
    label(l.w - 146, l.h - 21, SOFT,
          box_state.owner.generation ? "Worker replaced" : "F4  Replace worker");
    if (desk.draft.size == MAX_TEXT) label(l.w - 48, l.h - 40, AMBER, "FULL");
    if (present(&display, fresh)) fresh = dirty = 0;
}

static unsigned character(struct key k) {
    static const unsigned scan[] = {0,   UP, DOWN, RIGHT,   LEFT,     HOME,
                                    END, 0,  DEL,  PAGE_UP, PAGE_DOWN};
    if (k.scan) return k.scan < sizeof(scan) / sizeof(scan[0]) ? scan[k.scan] : 0;
    return k.code == '\r' ? '\n' : k.code < 128 ? k.code : 0;
}

u64 keep_main(void *image, struct system *sys) {
    static const struct guid graphics_id = {
        0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};
    struct services *bs = sys->bs;
    struct loaded *app = interface(bs, image, &loaded_id);
    if (!app || !app->parent || !bs->stall || !sys->in || !sys->in->read) return UNSUPPORTED;
    radio = interface(bs, app->parent, &companion_id);
    if (!radio || radio->development != 1 || !bs->watchdog || bs->watchdog(0, 0x10000, 0, 0))
        return UNSUPPORTED;
    if (!display_mode(&display, interface(bs, sys->out_handle, &graphics_id)) &&
        !display_mode(&display, interface(bs, 0, &graphics_id)))
        return UNSUPPORTED;
    if (sys->out && sys->out->cursor) sys->out->cursor(sys->out, 0);
    radio->repaint = paint;
    for (;;) {
        if (dirty) paint();
        const char *before = radio->label;
        if (radio->active) radio->poll(page, block);
        if (before != radio->label) dirty = 1;
        struct key k;
        if (!sys->in->read(sys->in, &k)) {
            dirty = 1;
            if (k.scan == 23 || k.code == 27) {
                if (leaving) break;
                leaving = 1;
            } else {
                leaving = 0;
                if (k.scan == 16) {
                    link_event(&box_state, 0);
                    radio->power(radio->active ? 0 : 2);
                    dirty = 1;
                } else if (!local_key(&box_state, k.scan, &desk.draft))
                    action(&desk, character(k));
            }
        }
        if (!dirty) bs->stall(3000);
    }
    radio->repaint = 0;
    return 0;
}
