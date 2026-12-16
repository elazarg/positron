#include "seed.h"
#include "../display.c"

_Alignas(16) u8 ble_stack[32768];
static struct screen panel;
static u32 visible, verified;
extern void key_init(void);
extern int key_poll(void);

enum { COLS = 19, ROWS = 7 };
static char cells[ROWS * COLS];
static u32 cursor, dirty, focus = 2;

/* Buffer a whole VM slice. Only the keyboard loop repaints the text area. */
void console_byte(u8 c) {
    if (c == '\b') {
        if (cursor) cells[--cursor] = 0;
    } else if (c == '\n' || c == '\t') {
        u32 end = cursor + COLS - cursor % COLS;
        if (c == '\t') end = lesser(end, cursor + 4 - cursor % COLS % 4);
        while (cursor < end) cells[cursor++] = 0;
    } else if (c >= 32 && c <= 126) {
        cells[cursor++] = c;
    }
    if (cursor == sizeof(cells)) {
        cursor -= COLS;
        for (u32 i = 0; i < cursor; i++) cells[i] = cells[i + COLS];
        for (u32 i = cursor; i < sizeof(cells); i++) cells[i] = 0;
    }
    dirty = 1;
}

static void redraw(void) {
    if (focus != (u32)waiting()) {
        focus = waiting();
        box(&panel, 268, 164, 228, 14, BG);
        text(&panel, 268, 164, 2, focus ? GREEN : CYAN, focus ? "PROGRAM INPUT" : "LOCAL PAD");
    }
    if (!dirty) return;
    dirty = 0;
    box(&panel, 268, 186, 228, 128, BG);
    for (u32 i = 0; i < cursor; i++) {
        char ch[2] = {cells[i], 0};
        text(&panel, 268 + (i % COLS) * 12, 186 + (i / COLS) * 18, 2, WHITE, ch);
    }
    box(&panel, 268 + (cursor % COLS) * 12, 201 + (cursor / COLS) * 18, 10, 2, CYAN);
}

int keyboard_step(void) {
    redraw();
    int key = key_poll();
    if (key == 256) return 1;
    if (key == 27)
        local_pause();
    else if (key >= 0)
        local_key(key);
    return 0;
}

static void footer(int radio) {
    box(&panel, 0, 330, 496, 22, BG);
    u32 x = text(&panel, 0, 335, 1, CYAN, "ESC");
    text(&panel, x, 335, 1, DIM, "  LOCAL PAD");
    if (radio) {
        x = text(&panel, 148, 335, 1, CYAN, "F2");
        text(&panel, x, 335, 1, DIM, "  CHANGE KEY");
    }
    text(&panel, 396, 335, 1, DIM, "POWER OFF TO EXIT");
}

void phase(const char *name, u32 detail) {
    char hex[9] = {0};
    for (u32 i = 0; i < 8; i++) hex[i] = "0123456789ABCDEF"[(detail >> (28 - 4 * i)) & 15];
    box(&panel, 0, 53, 496, 36, BG);
    text(&panel, 0, 54, 3, CYAN, name);
    text(&panel, 402, 58, 2, WHITE, hex);
}

void disconnected(void) {
    if (visible) return;
    verified = 0;
    box(&panel, 0, 102, 496, 54, BG);
    text(&panel, 0, 110, 2, DIM, "KEY HIDDEN / F2 TO CHANGE");
}

void show_auth(u32 next) {
    phase("OPERATOR", next);
    if (!verified) {
        box(&panel, 0, 102, 496, 54, BG);
        text(&panel, 0, 110, 2, GREEN, "AUTHENTICATED");
        visible = 0;
        verified = 1;
    }
}

_Noreturn void stop(u32 code) {
    box(&panel, 0, 102, 496, 54, BG);
    phase("LINK DOWN", code);
    text(&panel, 0, 110, 2, RED, "LOCAL KEYBOARD ONLY");
    footer(0);
    for (;;) {
        if (keyboard_step()) local_pause();
        wait_ticks(ticks_per_ms / 2);
    }
}

void plot(u32 offset, u32 color) {
    if (offset < 256 * 128) box(&panel, offset % 256, 186 + offset / 256, 1, 1, color & 0xffffff);
}

/* A pair of orbits on a dotted grid, inside the replaceable plot area. */
static void canvas(void) {
    for (int y = -64; y < 64; y++) {
        for (int x = -128; x < 128; x++) {
            u32 color = 0;
            if (!(x % 12) && !(y % 12)) color = LINE;
            for (int sign = -1; sign <= 1; sign += 2) {
                int a = 2 * x + sign * y, b = x - sign * 2 * y;
                int radius = a * a + 12 * b * b;
                if (radius > 52900 && radius < 57100) color = sign > 0 ? CYAN : 0x287691;
            }
            if (x * x + y * y <= 144) color = GREEN;
            if ((x - 83) * (x - 83) + (y - 51) * (y - 51) <= 20) color = WHITE;
            if (color) plot((y + 64) * 256 + x + 128, color);
        }
    }
    box(&panel, 122, 249, 13, 3, BG);
    box(&panel, 127, 244, 3, 13, BG);
}

static u64 random_word(void) {
    for (int i = 0; i < 32; i++) {
        u64 x;
        u8 ok;
        __asm__ volatile("rdrand %0; setc %1" : "=r"(x), "=qm"(ok));
        if (ok && x && x != ~0ULL) return x;
    }
    stop(0x501);
}

void rekey(void) {
    u64 secret[2] = {random_word(), random_word()};
    if (secret[0] == secret[1]) stop(0x502);
    seed_init((u8 *)secret);
    visible = 1;
    verified = 0;
    box(&panel, 0, 102, 496, 54, BG);
    text(&panel, 0, 108, 1, DIM, "PRIVATE BOOT KEY / ENTER ON THE OPERATOR / DO NOT SHARE");
    char hex[33] = {0};
    for (u32 i = 0; i < 32; i++)
        hex[i] = "0123456789ABCDEF"[(((u8 *)secret)[i / 2] >> (i % 2 ? 0 : 4)) & 15];
    text(&panel, 0, 134, 2, WHITE, hex);
}

_Noreturn void bootstrap(const struct boot_info *boot) {
    u32 k = lesser(boot->width / 544, boot->height / 384);
    volatile u32 *fb = (volatile u32 *)boot->framebuffer;
    panel = (struct screen){fb + (boot->height - 352 * k) / 2 * boot->stride +
                                (boot->width - 496 * k) / 2,
                            boot->stride,
                            boot->format,
                            k,
                            496,
                            0};
    fill(fb, boot->stride, boot->width, boot->height, pixel(BG, boot->format));
    box(&panel, 0, 0, 5, 22, CYAN);
    box(&panel, 5, 0, 10, 4, CYAN);
    box(&panel, 5, 9, 10, 4, CYAN);
    box(&panel, 14, 2, 5, 9, CYAN);
    box(&panel, 15, 14, 3, 9, GREEN);
    box(&panel, 12, 17, 9, 3, GREEN);
    u32 x = text(&panel, 34, 4, 2, WHITE, "POSITRON");
    text(&panel, x, 4, 2, DIM, " / X86-64");
    text(&panel, 354, 4, 2, CYAN, "BLUETOOTH LE");
    box(&panel, 0, 38, 496, 1, LINE);
    box(&panel, 0, 92, 496, 1, LINE);
    box(&panel, 0, 324, 496, 1, LINE);
    text(&panel, 0, 164, 2, DIM, "CANVAS");
    footer(1);
    canvas();
    dirty = 1;
    redraw();
    key_init();
    u32 a, b, c, d;
    __asm__ volatile("cpuid" : "=a"(a), "=b"(b), "=c"(c), "=d"(d) : "a"(1));
    if (!(c & (1 << 30))) stop(0x500);
    if (!ticks_per_ms) stop(0x504);
    usb_init();
    rekey();
    radio_loop();
    stop(0x503);
}
