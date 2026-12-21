/* Local workspace contract. Only the adapter deals with device protocols.
 * A capability can be reported before any successful interaction with it. */
#ifndef POSITRON_PORTABLE_DESKTOP_H
#define POSITRON_PORTABLE_DESKTOP_H

enum { RADIO, CPU, POINTER, KEYBOARD, DISPLAY, NETWORK, USB, MEMORY, CARDS };
enum { UNKNOWN, REPORTED, WORKING };
enum { MAP, DEVICES, NOTE, DRIVERS };
enum { UP = 256, DOWN, LEFT, RIGHT, HOME, END, DEL, PAGE_UP, PAGE_DOWN };
enum { ROWS = 12, COLS = 48, MAX_TEXT = 4096, MAX_DEVICES = 128 };
enum { UNCHANGED, REDRAW, REFRESH, INSPECT, START };
enum { ABSENT, PRESENT, IN_USE, INCOMPATIBLE, DAMAGED, REFUSED, NO_GRAPHICS };

struct card {
    unsigned state;
    char value[24], detail[38];
};
struct inventory {
    struct card card[CARDS];
    char rows[MAX_DEVICES][64];
    unsigned count, partial;
};
struct note {
    char text[MAX_TEXT];
    unsigned size, cursor;
};
struct page {
    char line[ROWS][COLS + 1];
    unsigned x, y, first, words;
};
struct desktop {
    struct inventory facts;
    struct note draft;
    unsigned view, previous, selected, first, key_seen, pointer_seen;
    unsigned mouse_driver, pack, confirm;
    char hardware[32], support[64];
};
const char *driver_status(unsigned);
const char *driver_action(const struct desktop *);
extern const char *const titles[CARDS];
extern const char *const states[3];
/* Adapters report a complete sample, including any disappeared services. */
void observe(struct desktop *, const struct inventory *);
void describe(struct card *, unsigned, const char *, const char *);
void add_device(struct inventory *, const char *);
unsigned action(struct desktop *, unsigned);
void layout_note(const struct note *, struct page *);
#endif
