/* Exercise the workspace without any firmware or board headers. */
#include <assert.h>
#include <string.h>
#include "desktop.h"

static void type(struct desktop *d, const char *s) {
    while (*s)
        assert(action(d, *s++) == REDRAW);
}

static void edit(void) {
    struct desktop d = {0};
    struct page p;
    assert(d.view == MAP);
    assert(action(&d, 'R') == REFRESH);
    assert(action(&d, LEFT) == REDRAW && d.selected == 1);
    assert(action(&d, UP) == REDRAW && d.selected == 7);
    assert(action(&d, RIGHT) == REDRAW && d.selected == 8);
    assert(action(&d, DOWN) == REDRAW && d.selected == 2);
    type(&d, "\ncad");
    assert(d.view == NOTE);
    action(&d, LEFT);
    type(&d, "\bo");
    action(&d, RIGHT);
    type(&d, "e\tR 8\nxyz");
    layout_note(&d.draft, &p);
    assert(!strcmp(p.line[0], "code    R 8") && p.words == 4);
    assert(!strcmp(p.line[1], "xyz") && p.y == 1 && p.x == 3);
    action(&d, UP);
    assert(d.draft.cursor == 3);
    action(&d, END);
    assert(d.draft.cursor == 11);
    action(&d, DOWN);
    assert(d.draft.cursor == 15);
    action(&d, HOME);
    action(&d, DEL);
    assert(d.draft.size == 14);
    type(&d, "\b");
    layout_note(&d.draft, &p);
    assert(p.y == 0 && p.x == 11 && !strcmp(p.line[0], "code    R 8yz"));
    assert(action(&d, 255) == UNCHANGED);
    type(&d, "\033");
    assert(d.view == MAP && d.selected == 2);
    type(&d, "0");
    assert(!d.selected);
}

static void full_buffer(void) {
    struct desktop d = {0};
    struct page p;
    type(&d, "\033");
    assert(action(&d, '\b') == UNCHANGED && action(&d, DEL) == UNCHANGED);
    for (unsigned i = 0; i < COLS; ++i)
        type(&d, "a");
    layout_note(&d.draft, &p);
    assert(strlen(p.line[0]) == COLS && p.y == 1 && p.x == 0);
    for (unsigned i = COLS; i < MAX_TEXT; ++i)
        type(&d, "b");
    assert(d.draft.size == MAX_TEXT && d.draft.cursor == MAX_TEXT);
    assert(action(&d, 'x') == UNCHANGED && action(&d, '\t') == UNCHANGED);
    layout_note(&d.draft, &p);
    assert(p.first > 0 && p.y == ROWS - 1 && p.x == MAX_TEXT % COLS && p.words == 1);
    for (unsigned i = 0; i < MAX_TEXT; ++i)
        action(&d, LEFT);
    assert(d.draft.cursor == 0 && action(&d, 'x') == UNCHANGED);
    action(&d, DEL);
    assert(action(&d, '\t') == UNCHANGED);
    type(&d, "Z");
    assert(d.draft.text[0] == 'Z' && d.draft.text[COLS - 1] == 'a');
    assert(d.draft.text[COLS] == 'b' && d.draft.text[MAX_TEXT - 1] == 'b');
    d.draft = (struct note){0};
    for (unsigned i = 0; i < ROWS + 1; ++i)
        type(&d, "\n");
    layout_note(&d.draft, &p);
    assert(p.first == 2 && p.x == 0 && p.y == ROWS - 1 && !p.words);
}

static void changes(void) {
    struct desktop d = {0};
    struct inventory f = {0};
    for (unsigned i = 0; i <= MAX_DEVICES; ++i)
        add_device(&f, "USB");
    assert(f.count == MAX_DEVICES && f.partial);
    describe(&f.card[POINTER], REPORTED, "Pointer", "Mouse");
    observe(&d, &f);
    type(&d, "3\t");
    assert(d.view == DEVICES);
    action(&d, PAGE_DOWN);
    assert(d.first == ROWS);
    action(&d, UP);
    action(&d, PAGE_UP);
    assert(d.first == 0);
    action(&d, END);
    action(&d, DOWN);
    assert(d.first == MAX_DEVICES - ROWS);
    type(&d, "\033scratch\033");
    assert(d.view == DEVICES && action(&d, 'r') == REFRESH);
    d.key_seen = d.pointer_seen = 1;
    f = (struct inventory){0};
    observe(&d, &f);
    assert(!d.first && !d.key_seen && !d.pointer_seen && d.selected == 3);
    assert(d.facts.card[POINTER].state == UNKNOWN && !d.facts.count);
    assert(d.view == DEVICES && d.draft.size == 7 && !memcmp(d.draft.text, "scratch", 7));
    memset(&f, 0xff, sizeof(f));
    observe(&d, &f);
    assert(d.facts.count == MAX_DEVICES && d.facts.partial);
    assert(d.facts.card[KEYBOARD].state == UNKNOWN);
    assert(d.facts.rows[0][0] == '?' && d.facts.rows[0][63] == 0);
}

static void drivers(void) {
    struct desktop d = {0};
    struct inventory f = {0};
    type(&d, "\t\033drY\033");
    assert(d.view == DEVICES && d.draft.size == 3);
    assert(action(&d, 'D') == INSPECT && d.view == DRIVERS);
    for (unsigned i = ABSENT; i <= NO_GRAPHICS; ++i) {
        if (i == PRESENT) continue;
        d.pack = i;
        assert(action(&d, '\n') == UNCHANGED && action(&d, 'y') == UNCHANGED);
    }
    d.pack = PRESENT;
    assert(action(&d, 'Y') == UNCHANGED);
    assert(action(&d, '\n') == REDRAW && d.confirm);
    assert(action(&d, '\n') == UNCHANGED && d.confirm);
    assert(action(&d, 'R') == REFRESH);
    observe(&d, &f);
    assert(!d.confirm && d.pack == ABSENT && action(&d, 'y') == UNCHANGED);
    d.pack = PRESENT;
    assert(action(&d, '\n') == REDRAW);
    assert(action(&d, 'D') == REDRAW && d.view == DEVICES && !d.confirm);
    assert(!memcmp(d.draft.text, "drY", 3));
    assert(action(&d, 'd') == INSPECT);
    d.pack = PRESENT;
    assert(action(&d, '\n') == REDRAW && action(&d, 'y') == START);
    assert(!d.confirm && action(&d, 'Y') == UNCHANGED);
}

int main(void) {
    drivers();
    edit();
    changes();
    full_buffer();
}
