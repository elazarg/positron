#include "desktop.h"

const char *const titles[CARDS] = {"BLUETOOTH", "PROCESSOR", "POINTER", "KEYBOARD",
                                   "DISPLAY",   "NETWORK",   "USB",     "MEMORY"};
const char *const states[3] = {"UNKNOWN", "REPORTED", "WORKING"};

static void copy(char *to, unsigned n, const char *s) {
    while (n > 1 && *s) {
        *to++ = *s >= ' ' && *s <= '~' ? *s : '?';
        ++s;
        --n;
    }
    *to = 0;
}

void describe(struct card *card, unsigned state, const char *value, const char *detail) {
    card->state = state <= WORKING ? state : UNKNOWN;
    copy(card->value, sizeof(card->value), value);
    copy(card->detail, sizeof(card->detail), detail);
}

void add_device(struct inventory *f, const char *s) {
    if (f->count >= MAX_DEVICES)
        f->partial = 1;
    else
        copy(f->rows[f->count++], sizeof(f->rows[0]), s);
}

static unsigned last_page(const struct desktop *d) {
    return d->facts.count > ROWS ? d->facts.count - ROWS : 0;
}

void observe(struct desktop *d, const struct inventory *facts) {
    /* Preserve edits and navigation independently of changes to hardware.
     * Recheck input after each discovery instead of assuming the same device. */
    for (unsigned i = 0; i < CARDS; ++i) {
        const struct card *c = &facts->card[i];
        describe(&d->facts.card[i], c->state, c->value, c->detail);
    }
    d->facts.partial = facts->partial || facts->count > MAX_DEVICES;
    d->facts.count = facts->count > MAX_DEVICES ? MAX_DEVICES : facts->count;
    for (unsigned i = 0; i < d->facts.count; ++i)
        copy(d->facts.rows[i], sizeof(d->facts.rows[i]), facts->rows[i]);
    d->key_seen = d->pointer_seen = 0;
    d->pack = ABSENT;
    d->confirm = 0;
    if (d->first > last_page(d)) d->first = last_page(d);
}

/* Wrap once, identically for the caret and the two display backends.
 * A full row leaves the cursor at column zero of the next visual row. */
static unsigned row_end(const struct note *n, unsigned start) {
    unsigned i = start;
    while (i < n->size && i - start < COLS && n->text[i] != '\n')
        ++i;
    return i;
}

static unsigned next_row(const struct note *n, unsigned start) {
    unsigned end = row_end(n, start);
    return end - start == COLS ? end : end + 1;
}

static unsigned current_row(const struct note *n, unsigned *previous, unsigned *row) {
    unsigned start = 0;
    *previous = *row = 0;
    for (;;) {
        unsigned next = next_row(n, start);
        if (next > n->cursor) return start;
        *previous = start;
        start = next;
        ++*row;
    }
}

void layout_note(const struct note *n, struct page *p) {
    unsigned prev, row;
    unsigned start = current_row(n, &prev, &row);
    p->x = n->cursor - start;
    p->first = row < ROWS ? 0 : row + 1 - ROWS;
    p->y = row - p->first;
    p->words = 0;
    for (unsigned i = 0; i < n->size; ++i)
        p->words += n->text[i] > ' ' && (!i || n->text[i - 1] <= ' ');
    start = 0;
    for (unsigned i = 0; i < p->first; ++i)
        start = next_row(n, start);
    for (unsigned y = 0; y < ROWS; ++y) {
        unsigned end = row_end(n, start);
        for (unsigned j = start; j < end; ++j)
            p->line[y][j - start] = n->text[j];
        p->line[y][end - start] = 0;
        start = next_row(n, start);
    }
}

static unsigned edit(struct note *n, unsigned key) {
    unsigned previous, row;
    unsigned start = current_row(n, &previous, &row);
    unsigned column = n->cursor - start;
    if (key == LEFT && n->cursor)
        --n->cursor;
    else if (key == RIGHT && n->cursor < n->size)
        ++n->cursor;
    else if (key == HOME)
        n->cursor = start;
    else if (key == UP || key == DOWN || key == END) {
        unsigned line = key == UP ? previous : key == DOWN ? next_row(n, start) : start;
        if (line > n->size) return UNCHANGED;
        unsigned end = row_end(n, line);
        n->cursor = key == END || line + column > end ? end : line + column;
    } else if ((key == '\b' && n->cursor) || (key == DEL && n->cursor < n->size)) {
        if (key == '\b') --n->cursor;
        --n->size;
        for (unsigned i = n->cursor; i < n->size; ++i)
            n->text[i] = n->text[i + 1];
        n->text[n->size] = 0;
    } else if ((key >= ' ' && key <= '~') || key == '\n' || key == '\t') {
        unsigned count = key == '\t' ? 4 - column % 4 : 1;
        if (n->size + count > MAX_TEXT) return UNCHANGED;
        for (unsigned i = n->size; i > n->cursor; --i)
            n->text[i + count - 1] = n->text[i - 1];
        n->size += count;
        for (unsigned i = 0; i < count; ++i)
            n->text[n->cursor++] = key == '\t' ? ' ' : (char)key;
    } else
        return UNCHANGED;
    return REDRAW;
}

const char *driver_status(unsigned status) {
    static const char *const messages[] = {
        "Not installed", "Available", "Active", "No hardware match",
        "File check failed", "Could not start", "Needs graphics"};
    return messages[status <= NO_GRAPHICS ? status : REFUSED];
}

const char *driver_action(const struct desktop *d) {
    return d->confirm ? "Y   CONFIRM SWITCH" : "ENTER   OPEN DASHBOARD";
}

unsigned action(struct desktop *d, unsigned key) {
    if (d->view != NOTE && (key == 'd' || key == 'D' || (d->view == DRIVERS && key == 27))) {
        d->confirm = 0;
        if (d->view == DRIVERS) {
            d->view = d->previous;
            return REDRAW;
        }
        d->previous = d->view;
        d->view = DRIVERS;
        return INSPECT;
    }
    if (d->view == DRIVERS) {
        if (key == 'r' || key == 'R') return REFRESH;
        if (d->pack != PRESENT) return UNCHANGED;
        if (key == '\n' && !d->confirm) {
            d->confirm = 1;
            return REDRAW;
        }
        if (d->confirm && (key == 'y' || key == 'Y')) {
            d->confirm = 0;
            return START;
        }
        return UNCHANGED;
    }
    if (key == 27) {
        if (d->view == NOTE)
            d->view = d->previous;
        else {
            d->previous = d->view;
            d->view = NOTE;
        }
    } else if (d->view == NOTE)
        return edit(&d->draft, key);
    else if (key == '\t')
        d->view = d->view == MAP ? DEVICES : MAP;
    else if (key == 'r' || key == 'R')
        return REFRESH;
    else if (key >= '0' && key <= '0' + CARDS) {
        d->selected = key - '0';
        d->view = MAP;
    } else if (d->view == DEVICES) {
        unsigned step = key == PAGE_DOWN || key == PAGE_UP ? ROWS : 1;
        if (key == HOME)
            d->first = 0;
        else if (key == END)
            d->first = last_page(d);
        else if (key == UP || key == PAGE_UP)
            d->first = d->first >= step ? d->first - step : 0;
        else if (key == DOWN || key == PAGE_DOWN)
            d->first = d->first + step < last_page(d) ? d->first + step : last_page(d);
        else
            return UNCHANGED;
    } else if (key == UP || key == DOWN || key == LEFT || key == RIGHT) {
        unsigned offset = key == UP ? CARDS - 2 : key == DOWN ? 2 : key == LEFT ? CARDS - 1 : 1;
        d->selected = d->selected ? (d->selected - 1 + offset) % CARDS + 1 : 1;
    } else if (key == '\n')
        return action(d, 27);
    else
        return UNCHANGED;
    return REDRAW;
}
