/* Compose one bounded logical canvas. Only the presenter knows the firmware
 * pitch, pixel order and physical margins. No reads of video memory. */
#include "platform.h"
#define BLE_BOOT /* Include the printable ASCII half of the shared font. */
#include "../draw.h"

enum {
    MAX_W = 960,
    MAX_H = 600,
    PANEL = 0x0b2131,
    FOCUS = 0x10374a,
    EDGE = 0x1c4255,
    SOFT = 0x91b1c3,
    AMBER = 0xffca75
};
static u32 canvas[MAX_W * MAX_H], last[MAX_W * MAX_H];
static struct screen s = {.origin = canvas, .stride = MAX_W, .format = 1, .scale = 1};
static const u32 inks[] = {SOFT, CYAN, GREEN};

int display_mode(struct display *d, struct graphics *g) {
    d->gop = 0;
    d->direct = 0;
    if (!g || !g->mode || g->mode->current >= g->mode->count) return 0;
    const struct graphics_mode *m = g->mode;
    const struct mode_info *i = m->info;
    if (!i || m->info_size < sizeof(*i) || i->width < 640 || i->height < 360 || i->width > 16384 ||
        i->height > 16384 || i->format > 3)
        return 0;
    u64 end = (u64)i->stride * i->height * 4;
    d->direct = i->format < 2 && m->base && !(m->base & 3) && i->stride >= i->width &&
                end <= m->bytes && end < (1ull << 47) && m->base <= (1ull << 47) - end;
    if (!d->direct && !g->blt) return 0;
    d->gop = g;
    d->width = i->width;
    d->height = i->height;
    d->scale = lesser(i->width / 640, i->height / 360);
    d->w = lesser(i->width / d->scale, MAX_W);
    d->h = lesser(i->height / d->scale, MAX_H);
    d->left = (i->width - d->w * d->scale) / 2;
    d->top = (i->height - d->h * d->scale) / 2;
    return 1;
}

static void rect(u32 x, u32 y, u32 w, u32 h, u32 ink) { box(&s, x, y, w, h, ink); }

static void label(u32 x, u32 y, u32 ink, const char *str) { text(&s, x, y, 1, ink, str); }

static void frame(u32 x, u32 y, u32 w, u32 h, u32 edge, u32 color) {
    rect(x, y, w, h, edge);
    rect(x + 1, y + 1, w - 2, h - 2, color);
}

struct layout {
    unsigned w, h, cw, ch, side;
};
static struct layout geometry(const struct display *d) {
    unsigned side = (d->w * 2) / 5;
    return (struct layout){d->w, d->h, (d->w - side - 52) / 2, (d->h - 150) / 4, side};
}

static void logo(unsigned x, unsigned y) {
    static const u16 orbit[] = {0x001c, 0x0062, 0x0182, 0x0602, 0x0804, 0x1064,
                                0x2068, 0x4010, 0x4020, 0x40c0, 0x2300, 0x1c00};
    for (unsigned i = 0; i < 12; ++i)
        for (unsigned j = 0; j < 16; ++j)
            if (orbit[i] & (0x8000 >> j)) rect(x + 2 * j, y + 2 * i, 2, 2, CYAN);
    rect(x + 22, y + 1, 5, 5, GREEN);
}

static int inside(int x, int y, int left, int top, int w, int h) {
    return x >= left && y >= top && x < left + w && y < top + h;
}

/* The tabs and cards share their hit boxes with the drawing below. */
unsigned hit(const struct desktop *d, const struct display *g, int x, int y) {
    struct layout l = geometry(g);
    if (d->view == NOTE) return inside(x, y, l.w - 104, 47, 88, 24) ? 27 : 0;
    if (inside(x, y, l.w - 104, 47, 88, 24)) return 27;
    if (d->view == DRIVERS) {
        if (inside(x, y, l.w - 204, 47, 94, 24)) return 'r';
        if (d->pack != PRESENT) return 0;
        if (d->confirm) return inside(x, y, 32, l.h - 95, 166, 24) ? 'y' : 0;
        return inside(x, y, l.w - 198, l.h - 95, 166, 24) ? '\n' : 0;
    }
    if (inside(x, y, l.w - 404, 47, 94, 24)) return 'd';
    if (inside(x, y, l.w - 204, 47, 94, 24)) return '\t';
    if (inside(x, y, l.w - 304, 47, 94, 24)) return 'r';
    if (d->view == DEVICES) {
        if (inside(x, y, l.w - 156, l.h - 41, 64, 24)) return PAGE_UP;
        if (inside(x, y, l.w - 84, l.h - 41, 68, 24)) return PAGE_DOWN;
        return 0;
    }
    for (unsigned i = 0; i < CARDS; ++i)
        if (inside(x, y, 16 + i % 2 * (l.cw + 10), 82 + i / 2 * (l.ch + 8), l.cw, l.ch))
            return '1' + i;
    return inside(x, y, l.w - l.side - 16, 82, l.side, 4 * l.ch + 24) ? '0' : 0;
}

static void button(unsigned x, unsigned y, unsigned n, const char *name) {
    frame(x, y, n, 24, EDGE, FOCUS);
    label(x + 10, y + 9, CYAN, name);
}

static void header(const struct desktop *d, struct layout l) {
    rect(0, 0, l.w, l.h, BG);
    logo(14, 7);
    text(&s, 57, 12, 2, WHITE, "POSITRON");
    rect(169, 9, 1, 20, EDGE);
    label(184, 16, CYAN, "PORTABLE   /   " PORTABLE_VERSION);
    label(l.w - 179, 16, SOFT, "LOCAL SESSION");
    rect(l.w - 88, 15, 6, 8, GREEN);
    label(l.w - 73, 16, GREEN, "RAM ONLY");
    rect(16, 37, l.w - 32, 1, EDGE);
    const char *name = d->view == NOTE      ? "Scratchpad"
                       : d->view == DRIVERS ? "Drivers"
                       : d->view == DEVICES ? "Device list"
                                            : "This computer";
    text(&s, 16, 52, 2, WHITE, name);
    if (d->view == DRIVERS) button(l.w - 204, 47, 94, "R  REFRESH");
    if (d->view == MAP || d->view == DEVICES) {
        button(l.w - 404, 47, 94, "D  DRIVERS");
        button(l.w - 304, 47, 94, "R  REFRESH");
        button(l.w - 204, 47, 94, d->view == MAP ? "TAB  DEVICES" : "TAB  MAP");
    }
    button(l.w - 104, 47, 88, d->view == NOTE || d->view == DRIVERS ? "ESC  BACK" : "ESC  NOTE");
}

static const char *const hints[CARDS] = {
    "No pairing is needed to work here.", "This program runs on the boot CPU.",
    "Move or tap to test a pointer.",     "Press Esc to write a local note.",
    "Using the current display mode.",    "No association or traffic started.",
    "Tab shows the visible interfaces.",  "Press R to take another sample."};

static void overview(const struct desktop *d, struct layout l) {
    unsigned height = l.ch * 4 + 24;
    for (unsigned i = 0; i < CARDS; ++i) {
        const struct card *c = &d->facts.card[i];
        unsigned x = 16 + i % 2 * (l.cw + 10), y = 82 + i / 2 * (l.ch + 8), ink = inks[c->state];
        unsigned selected = d->selected == i + 1;
        frame(x, y, l.cw, l.ch, selected ? CYAN : EDGE, selected ? FOCUS : PANEL);
        rect(x + 10, y + 10, 16, 16, selected ? CYAN : ink);
        char n[] = {(char)('1' + i), 0};
        label(x + 15, y + 14, BG, n);
        label(x + 33, y + 14, ink, titles[i]);
        label(x + 11, y + l.ch - 19, WHITE, c->value);
    }
    unsigned x = l.w - l.side - 16, y = 82;
    frame(x, y, l.side, height, EDGE, PANEL);
    unsigned a = x + 16;
    if (d->selected) {
        unsigned i = d->selected - 1;
        const struct card *c = &d->facts.card[i];
        label(a, y + 19, CYAN, "DEVICE DETAIL");
        text(&s, a, y + 43, 2, WHITE, titles[i]);
        rect(a, y + 78, 6, 7, inks[c->state]);
        label(a + 13, y + 78, inks[c->state], states[c->state]);
        label(a, y + 105, WHITE, c->value);
        label(a, y + 126, SOFT, c->detail);
        label(a, y + 152, SOFT, hints[i]);
        label(a, y + height - 26, CYAN, "0  BACK TO OVERVIEW");
    } else {
        label(a, y + 19, CYAN, "WORKSPACE");
        text(&s, a, y + 43, 2, WHITE, "Ready offline");
        label(a, y + 74, SOFT, "Select a card to see what works.");
        label(a, y + 93, SOFT,
              d->draft.size ? "Press Esc to resume your note." : "Open a note with Esc.");
        rect(a, y + 121, l.side - 32, 1, EDGE);
        unsigned end = decimal(&s, a, y + 143, d->facts.count);
        label(end + 6, y + 143, SOFT,
              d->facts.partial ? "ENTRIES / PARTIAL LIST" : "INVENTORY ENTRIES");
        end = decimal(&s, a, y + 166, d->draft.size);
        label(end + 6, y + 166, SOFT, "CHARACTERS IN NOTE");
        label(a, y + height - 26, AMBER, "Power off clears the note.");
    }
    unsigned y0 = l.h - 28;
    label(16, y0, CYAN, "1-8  SELECT");
    label(105, y0, SOFT, "0  CLEAR");
    for (unsigned i = 0; i < 3; ++i) {
        unsigned pos = l.w - 309 + i * 102;
        rect(pos, y0, 6, 7, inks[i]);
        label(pos + 13, y0, inks[i], states[i]);
    }
}

static void devices(const struct desktop *d, struct layout l) {
    unsigned k = l.w >= 820 ? 2 : 1;
    unsigned step = (l.h - 174) / ROWS;
    frame(16, 82, l.w - 32, l.h - 137, EDGE, PANEL);
    text(&s, 29, 94, k, CYAN, "BUS  ADDRESS        ID          CLASS  DESCRIPTION");
    if (!d->facts.count) label(29, 132, SOFT, "Firmware returned no device records.");
    for (unsigned i = 0; i < ROWS && i + d->first < d->facts.count; ++i) {
        const char *row = d->facts.rows[d->first + i];
        text(&s, 29, 119 + i * step, k, WHITE, row);
    }
    unsigned x = 16;
    if (d->facts.count) {
        x = decimal(&s, x, l.h - 32, d->first + 1);
        x = text(&s, x, l.h - 32, 1, SOFT, "-");
        x = decimal(&s, x, l.h - 32, lesser(d->first + ROWS, d->facts.count));
        x = text(&s, x, l.h - 32, 1, SOFT, " OF ");
        x = decimal(&s, x, l.h - 32, d->facts.count);
    }
    label(x + 10, l.h - 32, d->facts.partial ? AMBER : SOFT,
          d->facts.partial ? "PARTIAL LIST" : "FIRMWARE INVENTORY");
    button(l.w - 156, l.h - 41, 64, "PG UP");
    button(l.w - 84, l.h - 41, 68, "PG DOWN");
}

static void drivers(const struct desktop *d, struct layout l) {
    unsigned y = 82 + (l.h - 360) / 5;
    frame(16, 82, l.w - 32, l.h - 137, EDGE, PANEL);
    text(&s, 32, y + 15, 2, WHITE, "USB mouse");
    text(&s, 268, y + 15, 2, d->mouse_driver == IN_USE ? GREEN : CYAN,
         driver_status(d->mouse_driver));
    label(32, y + 41, SOFT, "MOUSE.DRV   /   Adds one USB boot mouse if firmware leaves it free");
    rect(32, y + 63, l.w - 64, 1, EDGE);
    text(&s, 32, y + 80, 2, WHITE, "Native dashboard");
    text(&s, 268, y + 80, 2, d->pack == PRESENT ? GREEN : SOFT, driver_status(d->pack));
    label(32, y + 108, SOFT, "NATIVE.DRV");
    if (d->pack == PRESENT) {
        label(118, y + 108, CYAN, d->hardware);
        label(32, y + 127, WHITE, d->support);
        label(32, l.h - 122, AMBER, "Switching clears this session and its note. Reboot to return.");
        button(d->confirm ? 32 : l.w - 198, l.h - 95, 166, driver_action(d));
        if (d->confirm) label(216, l.h - 86, AMBER, "ESC   CANCEL");
    } else {
        label(32, y + 135, WHITE, "The portable workspace is still available.");
    }
    label(16, l.h - 32, SOFT, "Driver files come from this boot volume only.");
}

static void notebook(const struct desktop *d, struct layout l) {
    struct page p;
    layout_note(&d->draft, &p);
    frame(16, 82, l.w - 32, l.h - 137, EDGE, PANEL);
    unsigned step = (l.h - 165) / ROWS;
    unsigned k = 2;
    unsigned margin = (l.w - COLS * 6 * k) / 2;
    for (unsigned row = 0; row < ROWS; ++row) {
        unsigned y = 100 + step * row;
        text(&s, margin, y, k, WHITE, p.line[row]);
        if (row == p.y) rect(margin + p.x * 6 * k, y + 7 * k, 5 * k, 2, CYAN);
    }
    unsigned x = decimal(&s, 16, l.h - 32, d->draft.size);
    x = text(&s, x, l.h - 32, 1, SOFT, " / 4096    WORDS ");
    x = decimal(&s, x, l.h - 32, p.words);
    if (d->draft.size == MAX_TEXT) label(x + 16, l.h - 32, AMBER, "FULL");
    label(l.w - 260, l.h - 32, AMBER, "ASCII only. Power off clears this note.");
}

static void arrow(const struct cursor *c, struct layout l) {
    if (!c->shown) return;
    for (int i = 0; i < 13 && c->y + i < (int)l.h; ++i)
        for (int j = 0; j <= i / 2 && c->x + j < (int)l.w; ++j)
            rect(c->x + j, c->y + i, 1, 1,
                 !j || j == i / 2 || i == 12 ? BG
                 : c->down                   ? GREEN
                                             : WHITE);
}

static int present(const struct display *d, int fresh) {
    struct graphics *g = d->gop;
    struct display active;
    if (!display_mode(&active, g) || active.width != d->width || active.height != d->height ||
        active.direct != d->direct)
        return 0;
    const struct graphics_mode *mode = g->mode;
    const struct mode_info *info = mode->info;
    static u32 strip[16384];
    u32 k = d->scale, background = BG;
    if (fresh) {
        if (d->direct)
            fill((volatile u32 *)mode->base, info->stride, d->width, d->height,
                 pixel(BG, info->format));
        else if (g->blt(g, &background, 0, 0, 0, 0, 0, d->width, d->height, 0))
            return 0;
    }
    for (u32 y = 0; y < d->h; ++y) {
        u32 first = d->w, end = 0;
        for (u32 x = 0; x < d->w; ++x) {
            u32 i = y * MAX_W + x;
            if (!fresh && canvas[i] == last[i]) continue;
            last[i] = canvas[i];
            first = lesser(first, x);
            end = x + 1;
        }
        if (!end) continue;
        for (u32 x = first; x < end; ++x) {
            u32 rgb = canvas[y * MAX_W + x];
            if (d->direct) rgb = pixel(rgb, info->format);
            for (u32 j = 0; j < k; ++j)
                strip[(x - first) * k + j] = rgb;
        }
        u32 length = (end - first) * k, left = d->left + first * k;
        for (u32 j = 0; j < k; ++j) {
            u32 row = d->top + y * k + j;
            if (d->direct) {
                volatile u32 *dst = (volatile u32 *)mode->base + (u64)row * info->stride + left;
                for (u32 i = 0; i < length; ++i)
                    dst[i] = strip[i];
            } else if (g->blt(g, strip, 2, 0, 0, left, row, length, 1, 0))
                return 0;
        }
    }
    return 1;
}

int graphics_view(const struct display *g, const struct desktop *d, const struct cursor *c,
                  int fresh) {
    struct layout l = geometry(g);
    header(d, l);
    if (d->view == MAP) overview(d, l);
    if (d->view == DEVICES) devices(d, l);
    if (d->view == NOTE) notebook(d, l);
    if (d->view == DRIVERS) drivers(d, l);
    arrow(c, l);
    return present(g, fresh);
}
