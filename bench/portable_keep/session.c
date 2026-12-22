/* VM entry. Share the released adapter's private input and presentation
 * helpers in one translation unit. The lab and kit count and build those
 * same source files unchanged. Only this entry owns a copy service. */
#include "preview.h"
#include "main.c"
#include "graphics.c"
#include "text.c"

struct message progress(const struct keep *k, const struct note *draft) {
    if (folder_changed && k->state == UNCERTAIN)
        return (struct message){"Folder changed    /    Result unknown",
                                "F5  Recheck the original folder. No repeat write."};
    if (folder_changed && (k->state == SELECTED || k->state == QUEUED || k->state == IDLE))
        return (struct message){"Folder changed    /    Draft in RAM",
                                k->state == SELECTED ? "F2  Cancel selection" :
                                "Restore the selected folder. F5  Check again"};
    switch (k->state) {
    case IDLE:
        return (struct message){"RAM only", k->peer && !k->head ? "F2  Select VM store"
                                                                : "Waiting for an empty VM store."};
    case SELECTED:
        if (!draft->size)
            return (struct message){"VM store selected", "Type a note first.      F2  Cancel"};
        return (struct message){"VM store selected    /    Revision 1",
                                "F3  Keep this revision      F2  Cancel"};
    case QUEUED:
        return (struct message){"Waiting for VM store    /    Edits in RAM",
                                "Next check   Same store, still empty. F5  Check again"};
    case SENT:
        return (struct message){"Write unverified    /    Edits in RAM",
                                "Next check   Read revision 1 from VM store"};
    case READING:
        return (struct message){"Checking VM store    /    Edits in RAM",
                                "Next check   Compare revision 1 with the confirmed text"};
    case UNCERTAIN:
        return (struct message){"Readback unavailable    /    Result unknown",
                                "Next check   Read revision 1 on reconnect. F5  Check again"};
    case DIFFERENT:
        return (struct message){"Conflict    /    Draft in RAM",
                                "Inspect VM store before saving. No further writes."};
    case VERIFIED:
        return (struct message){same_revision(&k->snapshot, draft->text, draft->size)
                                    ? "Current revision verified"
                                    : "Earlier revision verified  /  Current edits in RAM",
                                "VM store    /    Revision 1 matched the confirmed text."};
    }
    return (struct message){"RAM only", ""};
}

static unsigned poll_key(struct system *sys) {
    struct key key;
    if (!sys->in || !sys->in->read || sys->in->read(sys->in, &key)) return UNCHANGED;
    if (!desktop.key_seen) {
        desktop.key_seen = 1;
        describe(&desktop.facts.card[KEYBOARD], WORKING, "KEY RECEIVED",
                 "Input reached this workspace.");
    }
    if (copy_key(&desktop, key.scan)) return REDRAW;
    return action(&desktop, translate(key));
}

/* The preview never substitutes for the byte comparison. A newline or a
 * longer draft is shown as an explicit truncation on either display. */
static void excerpt(char *out, const struct note *n) {
    unsigned i = 0;
    while (i < n->size && i < 24 && n->text[i] >= ' ' && n->text[i] <= '~') {
        out[i] = n->text[i];
        ++i;
    }
    if (i < n->size)
        for (unsigned j = 0; j < 3; ++j)
            out[i++] = '.';
    out[i] = 0;
}

static void paint(struct system *sys, int fresh) {
    char confirmed[28];
    excerpt(confirmed, &request_copy.snapshot);
    const struct display *g = &machine.screen;
    struct message m = progress(&request_copy, &desktop.draft);
    if (g->gop) {
        if (desktop.view != NOTE) {
            if (graphics_view(g, &desktop, &cursor, fresh)) return;
        } else {
            struct layout l = geometry(g);
            header(&desktop, l);
            notebook(&desktop, l);
            rect(l.w - 73, 16, 60, 8, BG);
            label(l.w - 73, 16, GREEN, "VM TRIAL");
            if (*confirmed) {
                label(164, 57, SOFT, "CONFIRMED");
                label(232, 57, WHITE, confirmed);
            }
            rect(0, l.h - 54, l.w, 54, BG);
            label(16, l.h - 40, CYAN, m.status);
            label(16, l.h - 21, WHITE, m.next);
            label(l.w - 292, l.h - 40, SOFT, worker_status());
            if (desktop.draft.size == MAX_TEXT) label(l.w - 52, l.h - 21, AMBER, "FULL");
            arrow(&cursor, l);
            if (present(g, fresh)) return;
        }
        machine.screen.gop = 0;
    }
    struct output *out = sys->out;
    text_view(out, &desktop);
    if (desktop.view != NOTE || !out || !out->show) return;
    if (out->position) {
        out->position(out, 0, 0);
        line(out, "POSITRON   /   PORTABLE   " PORTABLE_VERSION, "   /   LOCAL   /   VM TRIAL", 0);
        out->position(out, 0, 17);
    }
    if (*confirmed) line(out, "CONFIRMED   ", confirmed, 0);
    line(out, m.status, 0, 0);
    line(out, m.next, 0, 0);
    line(out, worker_status(), 0, 0);
    if (out->position) {
        struct page p;
        layout_note(&desktop.draft, &p);
        out->position(out, p.x, p.y + 4);
    }
}

u64 keep_main(void *image, struct system *sys) {
    if (!image || !sys || sys->header.signature != 0x5453595320494249ULL ||
        sys->header.size < sizeof(*sys) || !sys->bs ||
        sys->bs->header.signature != 0x56524553544f4f42ULL ||
        sys->bs->header.size < sizeof(*sys->bs))
        return UNSUPPORTED;
    struct services *bs = sys->bs;
    if (bs->watchdog && bs->watchdog(0, 0x10000, 0, 0)) return UNSUPPORTED;
    void *timer = clock_event(bs);
    unsigned change = REFRESH;
    for (;;) {
        if (change == REFRESH) refresh(sys);
        if (change) paint(sys, change == REFRESH);
        u64 which;
        if (timer && bs->wait(1, &timer, &which)) {
            bs->close(timer);
            timer = 0;
        }
        if (!timer && bs->stall) bs->stall(16000);
        change = poll_key(sys);
        if (change) cursor.pressed = 0;
        if (copy_tick() && !change) change = REDRAW;
        if (change < REFRESH && machine.screen.gop) {
            unsigned mouse = pointer(&machine, &desktop, &cursor);
            if (mouse > change) change = mouse;
        }
    }
}
