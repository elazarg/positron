#include "seed.h"
#include "../display.c"

_Alignas(16) u8 ble_stack[32768];
static struct screen panel;
static u32 visible;
extern void key_init(void);

void phase(const char *name, u32 detail) {
    char hex[9] = {0};
    for (u32 i = 0; i < 8; i++) hex[i] = "0123456789ABCDEF"[(detail >> (28 - 4 * i)) & 15];
    box(&panel, 0, 58, 496, 26, BG);
    text(&panel, 0, 60, 2, CYAN, name);
    text(&panel, 384, 60, 2, WHITE, hex);
}

void authenticated(u32 next) {
    phase("OPERATOR", next);
    if (visible) {
        box(&panel, 0, 102, 496, 65, BG);
        text(&panel, 0, 110, 2, GREEN, "AUTHENTICATED");
        visible = 0;
    }
}

_Noreturn void stop(u32 code) {
    box(&panel, 0, 102, 496, 65, BG);
    phase("STOPPED", code);
    for (;;) __asm__ volatile("cli; hlt");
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
    seed_init((u8 *)secret);
    visible = 1;
    box(&panel, 0, 102, 496, 65, BG);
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
    text(&panel, 0, 0, 3, WHITE, "POSITRON / BLUETOOTH");
    box(&panel, 0, 38, 496, 1, LINE);
    text(&panel, 0, 335, 1, DIM, "1  CHANGE KEY / POWER OFF TO EXIT / ALL STATE IS VOLATILE");
    u32 a, b, c, d;
    __asm__ volatile("cpuid" : "=a"(a), "=b"(b), "=c"(c), "=d"(d) : "a"(1));
    if (!(c & (1 << 30))) stop(0x500);
    usb_init();
    key_init();
    rekey();
    radio_loop();
    stop(0x503);
}
