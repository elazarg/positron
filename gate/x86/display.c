#include "draw.h"

static void brand(const struct screen *s) {
    /* P with a positive charge. */
    box(s, 0, 0, 5, 22, CYAN);
    box(s, 5, 0, 10, 4, CYAN);
    box(s, 5, 9, 10, 4, CYAN);
    box(s, 14, 2, 5, 9, CYAN);
    box(s, 15, 14, 3, 9, GREEN);
    box(s, 12, 17, 9, 3, GREEN);
    u32 x = text(s, 34, 4, 2, WHITE, "POSITRON");
    text(s, x, 4, 2, DIM, " / X86-64");
}

static const char checks[6][32] = {
    "EXIT UEFI BOOT SERVICES",
    "PRIVATE PAGE TABLES AND IDT",
    "RING 3 RETURNED 42",
    "GATE READ BLOCKED",
    "TIMER PREEMPTION",
    "NEW USER CODE RETURNED 43",
};

static void frame(const struct screen *s, const struct boot_info *boot) {
    brand(s);
    text(s, s->width - 166, 4, 2, CYAN, "GATE SELF TEST");
    box(s, 0, 32, s->width, 1, LINE);
    for (u32 i = 0; i <= 6; ++i) box(s, 0, 130 + i*s->row, s->width, 1, LINE);

    u32 y = 145 + 6*s->row;
    u32 x = text(s, 0, y, 1, DIM, "UEFI FREE MEMORY  ");
    x = decimal(s, x, y, boot->conventional_pages / 256);
    text(s, x, y, 1, WHITE, " MIB");
    x = s->width + 2 - 12*6;
    for (u32 n = boot->width; n; n /= 10) x -= 6;
    for (u32 n = boot->height; n; n /= 10) x -= 6;
    x = text(s, x, y, 1, DIM, "DISPLAY  ");
    x = decimal(s, x, y, boot->width);
    x = text(s, x, y, 1, DIM, " X ");
    decimal(s, x, y, boot->height);
}

static void row(const struct screen *s, u32 i, int passed) {
    u32 y = 130 + i*s->row + (s->row - 14)/2;
    char number[] = {'0', (char)('1' + i), 0};
    text(s, 0, y, 2, passed ? CYAN : WAIT, number);
    text(s, 44, y, 2, passed ? WHITE : WAIT, checks[i]);
    box(s, s->width - 46, y, 46, 14, BG);
    text(s, s->width - 46, y, 2, passed ? GREEN : WAIT, passed ? "PASS" : "----");
}

static void summary(const struct screen *s, u32 stage, u32 done, u64 detail) {
    u32 color = !stage ? RED : stage == 6 ? GREEN : CYAN;
    char count[] = {'0', (char)('0' + stage), 0};
    char hex[19];
    hex[0] = '0';
    hex[1] = 'X';
    for (u32 i = 0; i < 16; ++i)
        hex[2 + i] = "0123456789ABCDEF"[(detail >> (60 - 4*i)) & 15];
    hex[18] = 0;

    box(s, 0, 47, s->width, 68, BG);
    text(s, 0, 47, 6, color, !stage ? "FAULT" : stage == 6 ? "PASS" : "RUNNING");
    text(s, 0, 101, 2, WHITE, !stage || stage == 6 ? "POWER OFF TO EXIT" : "CHECKS IN PROGRESS");
    u32 x = s->width - 214;
    if (stage) {
        text(s, x, 48, 2, color, count);
        text(s, x+24, 48, 2, DIM, " / 06 COMPLETE");
    } else {
        text(s, x, 48, 2, RED, "TEST HALTED");
    }
    for (u32 i = 0; i < 6; ++i)
        box(s, x + 37*i, 76, 29, 6, i < done ? (stage ? color : GREEN) : LINE);
    text(s, x, 101, 2, DIM, hex);
}

void display(const struct boot_info *boot, u32 stage, u64 detail) {
    static u64 previous_framebuffer;
    static u32 previous_stage;
    if (!boot->framebuffer || boot->format > 1 || boot->stride < boot->width ||
        boot->width < 640 || boot->height < 480 || stage > 6) return;
    u32 k = lesser(boot->width/512, boot->height/360);
    u32 width = lesser(boot->width/k - 32, 656);
    u32 height = lesser(boot->height/k - 32, 416);
    u32 left = (boot->width - k*width)/2;
    u32 top = (boot->height - k*height)/2;
    volatile u32 *fb = (volatile u32 *)boot->framebuffer;
    struct screen s = {fb + (u64)top*boot->stride + left, boot->stride, boot->format,
                       k, width, (height - 156)/6};

    /* The mode is fixed at handoff. Only the first call writes all pixels. */
    if (previous_framebuffer != boot->framebuffer || !previous_stage ||
        (stage && stage <= previous_stage)) {
        fill(fb, boot->stride, boot->width, boot->height, pixel(BG, boot->format));
        frame(&s, boot);
        for (u32 i = 0; i < 6; ++i) row(&s, i, i < stage);
    } else {
        for (u32 i = previous_stage; i < stage; ++i) row(&s, i, 1);
    }
    /* A fatal error retains the checks that actually completed. */
    u32 done = !stage && previous_framebuffer == boot->framebuffer ? previous_stage : stage;
    summary(&s, stage, done, detail);
    previous_framebuffer = boot->framebuffer;
    previous_stage = done;
}
