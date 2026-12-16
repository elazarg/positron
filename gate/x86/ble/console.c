#include "seed.h"
#include "../draw.h"

_Alignas(16) u8 ble_stack[32768];
static struct screen panel, surface;
static u32 visible, height;
u32 local_only;
static const char *last_phase;
static u32 last_detail;
extern void key_init(void);
extern int key_poll(void);

enum { COLS = 19, ROWS = 7 };
static char cells[ROWS * COLS];
static u32 cursor, dirty = 1, focus = 2;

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
        box(&surface, surface.width/2 - 39, 4, 78, 7, BG);
        text(&surface, surface.width/2 - 39, 4, 1, focus ? GREEN : CYAN, focus ? "PROGRAM INPUT" : "LOCAL PAD");
    }
    if (!dirty) return;
    dirty = 0;
    u32 x = local_only ? 134 : 268, y = local_only ? 182 : 186;
    box(&panel, x, y, 228, 128, BG);
    for (u32 i = 0; i < cursor; i++) {
        char ch[2] = {cells[i], 0};
        text(&panel, x + (i % COLS) * 12, y + (i / COLS) * 18, 2, WHITE, ch);
    }
    box(&panel, x + (cursor % COLS) * 12, y + 15 + (cursor / COLS) * 18, 10, 2, CYAN);
}

static void sound_label(int active) {
    box(&panel, 0, 120, 396, 9, BG);
    text(&panel, 0, 120, 1, CYAN, active == 1 ? "ULTRASONIC" :
         active == 2 ? "AUDIBLE TONES" : active == 3 ? "ULTRASONIC / RESTART" :
         "F3  ULTRASONIC    F4  AUDIBLE    F5  ULTRASONIC / RESTART");
}

int keyboard_step(void) {
    redraw();
    int key = key_poll();
    if (visible && audio_enabled) {
        int change = audio_step(key >= 257 && key <= 259 ? key - 256 : 0);
        if (change) sound_label(change);
    }
    if (key == 260 || key == 256) {
        if (local_only || key == 260) cursor = 0;
        local_only = key == 260;
        return 1;
    }
    if (key >= 257) return 0;
    if (key == 27)
        local_pause();
    else if (key >= 0)
        local_key(key);
    return 0;
}

static void hex_word(const struct screen *s, u32 x, u32 y, u32 detail) {
    /* Write each dot in its final color. Never blank the number first. */
    u32 k = s == &surface ? 1 : 2;
    for (u32 i = 0; i < 8; i++) {
        u8 ch = "0123456789ABCDEF"[(detail >> (28 - 4 * i)) & 15];
        for (u32 r = 0; r < 7; r++)
            for (u32 c = 0; c < 5; c++)
                box(s, x + k*(6*i + c), y + k*r, k, k, font[ch][r] & (16 >> c) ? WHITE : BG);
    }
}

static void status_line(const char *name, u32 detail) {
    /* Phase names are immutable literals. Polls normally change neither field. */
    if (name != last_phase) {
        box(&surface, 8, 4, 90, 7, BG);
        text(&surface, 8, 4, 1, CYAN, name);
    }
    if (!last_phase || detail != last_detail) hex_word(&surface, 102, 4, detail);
}

void phase(const char *name, u32 detail) {
    if (local_only) name = "LOCAL ONLY";
    status_line(name, detail);
    last_phase = name;
    last_detail = detail;
    for (u32 i = 0; i < sizeof(health.phase); i++)
        health.phase[i] = *name ? *name++ : 0;
}

static void buffer_count(void) {
    if (!usb_caps.hcs1 || usb_caps.hcs1 == ~0u || usb_caps.hcs2 == ~0u || usb_caps.pages == ~0u)
        return;
    u32 x = text(&panel, 270, 335, 1, DIM, "USB BUFFERS ");
    decimal(&panel, x, 335, usb_caps.count);
}

void show_auth(u32 next) {
    phase(health.trial ? "RAM TRIAL" : "OPERATOR", next);
    if (visible) {
        audio_stop();
        box(&panel, 0, 94, 496, 66, BG);
        visible = 0;
    }
}

_Noreturn void stop(u32 code) {
    trial_check(TRIAL_LINK);
    visible = 0;
    audio_stop();
    box(&panel, 0, 94, 496, 66, BG);
    status_line("LINK DOWN", code);
    box(&panel, 0, 53, 496, 36, BG);
    text(&panel, 0, 54, 3, RED, "LINK DOWN");
    hex_word(&panel, 402, 58, code);
    text(&panel, 0, 110, 2, RED, "LOCAL KEYBOARD ONLY");
    if (last_phase) {
        text(&panel, 270, 114, 1, DIM, last_phase);
        hex_word(&panel, 402, 110, last_detail);
    }
    if (usb_caps.hcs1 || usb_caps.hcs2 || usb_caps.pages) {
        hex_word(&panel, text(&panel, 0, 134, 2, DIM, "HCS1 "), 134, usb_caps.hcs1);
        hex_word(&panel, text(&panel, 168, 134, 2, DIM, "HCS2 "), 134, usb_caps.hcs2);
        hex_word(&panel, text(&panel, 336, 134, 2, DIM, "PAGE "), 134, usb_caps.pages);
    }
    box(&panel, 0, 330, 496, 22, BG);
    buffer_count();
    for (;;) {
        if (keyboard_step()) local_pause();
        wait_ticks(ticks_per_ms / 2);
    }
}

/* The top 16 logical rows always belong to the keyboard and link. */
u32 dimensions(void) { return (height << 16) | surface.width; }

void span(u32 xy, u32 color, u32 length) {
    u32 x = xy & 65535, y = xy >> 16;
    if (x < surface.width && y < height && length && length <= 64)
        box(&surface, x, y + 16, lesser(length, surface.width - x), 1, color & 0xffffff);
}

void plot(u32 offset, u32 color) {
    if (offset < 256 * 128) box(&panel, offset % 256, 186 + offset / 256, 1, 1, color & 0xffffff);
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
    audio_stop();
    audio_prepare((u8 *)secret);
    seed_init((u8 *)secret);
    visible = !local_only;
    dirty = 1;
    box(&surface, 0, 16, surface.width, height, BG);
    if (local_only) {
        text(&panel, 134, 156, 2, CYAN, "LOCAL ONLY");
        text(&panel, 134, 320, 1, DIM, "F2  PAIR AGAIN");
        phase("LOCAL ONLY", 0);
        return;
    }
    if (drawing_size % 8 == 0)
        for (u32 i = 0; i < drawing_size / 4; i += 2) {
            u32 x = drawing[i] & 65535, y = drawing[i] >> 16;
            if (x < 496 && y < 352) box(&panel, x, y, 1, 1, drawing[i + 1] & 0xffffff);
        }
    box(&panel, 0, 94, 496, 66, BG);
    box(&panel, 268, 330, 100, 22, BG);
    buffer_count();
    text(&panel, 0, 108, 1, DIM, "PRIVATE BOOT KEY / ENTER ON THE OPERATOR / DO NOT SHARE");
    if (audio_enabled) sound_label(0);
    char hex[33] = {0};
    for (u32 i = 0; i < 32; i++)
        hex[i] = "0123456789ABCDEF"[(((u8 *)secret)[i / 2] >> (i % 2 ? 0 : 4)) & 15];
    text(&panel, 0, 134, 2, WHITE, hex);
    u8 qr[25][25];
    key_qr((const u8 *)secret, qr);
    /* Four light modules of quiet zone on all sides. Clear with the digits. */
    box(&panel, 430, 94, 66, 66, 0xffffff);
    for (u32 y = 0; y < 25; y++)
        for (u32 x = 0; x < 25; x++)
            if (qr[y][x] & 1) box(&panel, 438 + x * 2, 102 + y * 2, 2, 2, 0);
}

_Noreturn void bootstrap(const struct boot_info *boot) {
    u32 k = lesser(boot->width / 544, boot->height / 384);
    volatile u32 *fb = (volatile u32 *)boot->framebuffer;
    panel = (struct screen){.origin = fb + (boot->height - 352 * k) / 2 * boot->stride +
                                         (boot->width - 496 * k) / 2,
                            .stride = boot->stride, .format = boot->format, .scale = k, .width = 496};
    fill(fb, boot->stride, boot->width, boot->height, pixel(BG, boot->format));
    surface = (struct screen){fb, boot->stride, boot->format, k, lesser(boot->width / k, 65535), 0};
    height = lesser(boot->height / k - 16, 65535);
    text(&surface, surface.width - 194, 4, 1, DIM, "ESC PAD   F2 KEY   CTRL ALT DEL");
    box(&surface, 0, 15, surface.width, 1, LINE);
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
