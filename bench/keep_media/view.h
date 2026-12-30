/* Use the current firmware mode and repaint only changed scan lines.
 * Freeze the geometry before showing any storage or power prompt. */
#define BLE_BOOT
#include "../../gate/x86/draw.h"

enum { MAX_W = 960, MAX_H = 600, MAX_SCALE = 6, EDGE = 0x1c4255, SOFT = 0x91b1c3, PANEL = 0x0b2131 };
_Static_assert(COLS * 12 <= 640 - 32 && ROWS * 16 <= 360 - 165, "Scratchpad fits");
static struct graphics *output;
static u32 canvas[MAX_W * MAX_H], previous[MAX_W * MAX_H];
static struct screen sheet = {.origin = canvas, .format = 1, .scale = 1};
static unsigned W, H, scale, screen_width, screen_height, mode_number;

static int ready_screen(void) {
    const struct graphics_mode *m = output ? output->mode : 0;
    if (!m || m->current >= m->count || m->info_size < sizeof(*m->info) || !m->info ||
        m->info->format > 3 || !output->blt)
        return 0;
    unsigned w = m->info->width, h = m->info->height;
    if (scale) return w == screen_width && h == screen_height && m->current == mode_number;
    if (w < 640 || h < 360 || w > 16384 || h > 16384) return 0;
    screen_width = w;
    screen_height = h;
    mode_number = m->current;
    scale = lesser(lesser(w / 640, h / 360), MAX_SCALE);
    sheet.stride = W = lesser(w / scale, MAX_W);
    H = lesser(h / scale, MAX_H);
    return 1;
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
    static u32 strip[MAX_W * MAX_SCALE * MAX_SCALE];
    unsigned dx = (screen_width - W * scale) / 2, dy = (screen_height - H * scale) / 2;
    u32 bg = BG;
    if (fresh && (W * scale != screen_width || H * scale != screen_height) &&
        output->blt(output, &bg, 0, 0, 0, 0, 0, screen_width, screen_height, 0))
        return 0;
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
        unsigned width = scale * (right - left);
        for (unsigned i = 0; i < width; ++i)
            strip[i] = canvas[y * W + left + i / scale];
        for (unsigned i = width; i < width * scale; ++i)
            strip[i] = strip[i - width];
        if (output->blt(output, strip, 2, 0, 0, dx + left * scale, dy + y * scale, width, scale, 0))
            return 0;
    }
    return 1;
}
