/* One 80 by 25 console. Keep one column and one line clear to avoid
 * scrolling. Send only printable characters and our own line endings. */
#include "platform.h"

static void line(struct output *out, const char *a, const char *b, const char *c) {
    const char *parts[] = {a, b, c};
    u16 buffer[82];
    unsigned n = 0;
    for (unsigned i = 0; i < 3; ++i) {
        const char *p = parts[i];
        while (p && *p && n < 79)
            buffer[n++] = (u8)*p++;
    }
    buffer[n++] = '\r';
    buffer[n++] = '\n';
    buffer[n] = 0;
    out->show(out, buffer);
}

void text_view(struct output *out, const struct desktop *d) {
    if (!out || !out->show) return;
    if (out->cursor) out->cursor(out, 0);
    if (out->clear)
        out->clear(out);
    else if (out->position)
        out->position(out, 0, 0);
    line(out, "POSITRON   /   PORTABLE   " PORTABLE_VERSION, "   /   LOCAL   /   RAM ONLY", 0);
    line(out, "", 0, 0);
    if (d->view == NOTE) {
        struct page p;
        layout_note(&d->draft, &p);
        line(out, "SCRATCHPAD     Esc  Back     Power off clears this note.", 0, 0);
        line(out, d->draft.size == MAX_TEXT ? "Full. Delete text before typing." : "", 0, 0);
        for (unsigned i = 0; i < ROWS; ++i)
            line(out, p.line[i], 0, 0);
        if (out->position && out->cursor && !out->position(out, p.x, 4 + p.y)) out->cursor(out, 1);
        return;
    }
    if (d->view == DRIVERS) {
        line(out, "DRIVERS     Esc  Back     R  Refresh     Boot volume only", 0, 0);
        line(out, "", 0, 0);
        line(out, "MOUSE.DRV    USB mouse           ", driver_status(d->mouse_driver), 0);
        line(out, "NATIVE.DRV   Native dashboard    ", driver_status(d->pack), 0);
        if (d->pack == PRESENT) {
            line(out, d->hardware, "   ", d->support);
            line(out, "Switching clears this session and its note. Reboot to return.", 0, 0);
            line(out, driver_action(d), "     Esc  Cancel", 0);
        }
        return;
    }
    if (d->view == DEVICES) {
        line(out, "DEVICE LIST     Arrows / PgUp / PgDn     Tab  Map", 0, 0);
        line(out, d->facts.partial ? "Partial inventory" : "Firmware inventory", 0, 0);
        for (unsigned i = d->first; i < d->facts.count && i < d->first + ROWS; ++i)
            line(out, d->facts.rows[i], 0, 0);
        if (!d->facts.count) line(out, "No records available.", 0, 0);
    } else {
        line(out, "THIS COMPUTER     1-8  Select     0  Clear     Tab  Devices", 0, 0);
        line(out, "", 0, 0);
        for (unsigned i = 0; i < CARDS; ++i) {
            const struct card *c = &d->facts.card[i];
            char index[] = {(char)('1' + i), ' ', ' ', 0};
            struct line title = {0};
            append(&title, index);
            append(&title, titles[i]);
            while (title.size < 16)
                append(&title, " ");
            append(&title, states[c->state]);
            while (title.size < 28)
                append(&title, " ");
            line(out, title.text, c->value, 0);
        }
        line(out, "", 0, 0);
        if (d->selected)
            line(out, titles[d->selected - 1], "   ", d->facts.card[d->selected - 1].detail);
    }
    line(out, "", 0, 0);
    line(out, "D  Drivers     R  Refresh     Esc  Note     All changes stay in memory.", 0, 0);
}
