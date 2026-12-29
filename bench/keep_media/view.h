/* The study always asks QEMU for 1280 x 800. Use GOP Blt for changed
 * scan lines and the shared font, layout and colors for the scratchpad.
 * No device map, other tabs, firmware mode changes or framebuffer access. */
#define BLE_BOOT
#include "../../gate/x86/draw.h"

enum { W = 640, H = 400, EDGE = 0x1c4255, SOFT = 0x91b1c3, PANEL = 0x0b2131 };
_Static_assert(COLS * 12 <= W - 32 && ROWS * 16 <= H - 165, "Scratchpad fits");
static struct graphics *output;
static u32 canvas[W * H], previous[W * H];
static struct screen sheet = {.origin = canvas, .stride = W, .format = 1, .scale = 1};

static int ready_screen(void) {
    const struct graphics_mode *m = output ? output->mode : 0;
    return m && m->current < m->count && m->info_size >= sizeof(*m->info) && m->info &&
           m->info->width == W * 2 && m->info->height == H * 2 && output->blt;
}

static void rect(u32 x, u32 y, u32 w, u32 h, u32 color) { box(&sheet, x, y, w, h, color); }

static void label(u32 x, u32 y, u32 ink, const char *str) { text(&sheet, x, y, 1, ink, str); }

static void notebook(const struct note *draft) {
    static const u16 orbit[] = {0x001c, 0x0062, 0x0182, 0x0602, 0x0804, 0x1064,
                                0x2068, 0x4010, 0x4020, 0x40c0, 0x2300, 0x1c00};
    rect(0, 0, W, H, BG);
    for (unsigned i = 0; i < 12; ++i)
        for (unsigned j = 0; j < 16; ++j)
            if (orbit[i] & (0x8000 >> j)) rect(14 + 2 * j, 7 + 2 * i, 2, 2, CYAN);
    rect(36, 8, 6, 6, GREEN);
    text(&sheet, 57, 12, 2, WHITE, "POSITRON");
    rect(169, 9, 1, 20, EDGE);
    label(184, 16, CYAN, "PORTABLE / " PORTABLE_VERSION);
    rect(16, 37, W - 32, 1, EDGE);
    text(&sheet, 16, 52, 2, WHITE, "Scratchpad");
    rect(16, 82, W - 32, H - 137, EDGE);
    rect(17, 83, W - 34, H - 139, PANEL);
    struct page page;
    layout_note(draft, &page);
    unsigned margin = (W - COLS * 12) / 2, step = (H - 165) / ROWS;
    for (unsigned i = 0; i < ROWS; ++i)
        text(&sheet, margin, 100 + step * i, 2, WHITE, page.line[i]);
    rect(margin + page.x * 12, 114 + page.y * step, 10, 2, CYAN);
}

static void arrow(const struct cursor *c) {
    for (int i = 0; i < 13; ++i)
        for (int j = 0; j <= i / 2; ++j)
            rect(c->x + j, c->y + i, 1, 1,
                 !j || j == i / 2 || i == 12 ? BG : c->down ? GREEN : WHITE);
}

static int present(int fresh) {
    if (!ready_screen()) return 0;
    static u32 strip[4 * W];
    for (unsigned y = 0; y < H; ++y) {
        unsigned left = W, right = 0;
        for (unsigned x = 0; x < W; ++x) {
            unsigned i = y * W + x;
            if (!fresh && previous[i] == canvas[i]) continue;
            previous[i] = canvas[i];
            left = lesser(left, x);
            right = x + 1;
        }
        if (!right) continue;
        unsigned width = 2 * (right - left);
        for (unsigned i = 0; i < width; ++i)
            strip[i] = strip[i + width] = canvas[y * W + left + i / 2];
        if (output->blt(output, strip, 2, 0, 0, left * 2, y * 2, width, 2, 0)) return 0;
    }
    return 1;
}
