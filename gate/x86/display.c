/* Direct GOP output after the firmware handoff. No firmware console, font
 * protocol, or framebuffer reads. All dimensions below use logical pixels. */
#include "boot.h"

enum {
    BG = 0x071521, LINE = 0x1c3446, WHITE = 0xeff7ff, DIM = 0x91aabf,
    CYAN = 0x61ddeb, GREEN = 0x60e6ad, RED = 0xff836e, WAIT = 0x698297,
};

/* Five bits per row. Include lower case and symbols for the program console. */
static const u8 font[][7] = {
    ['-'] = {0,0,0,31,0,0,0},         ['/'] = {1,1,2,4,8,16,16},
    ['0'] = {14,17,19,21,25,17,14},   ['1'] = {4,12,4,4,4,4,14},
    ['2'] = {14,17,1,2,4,8,31},       ['3'] = {30,1,1,14,1,1,30},
    ['4'] = {2,6,10,18,31,2,2},       ['5'] = {31,16,16,30,1,1,30},
    ['6'] = {14,16,16,30,17,17,14},   ['7'] = {31,1,2,4,8,8,8},
    ['8'] = {14,17,17,14,17,17,14},   ['9'] = {14,17,17,15,1,1,14},
    ['A'] = {14,17,17,31,17,17,17},   ['B'] = {30,17,17,30,17,17,30},
    ['C'] = {15,16,16,16,16,16,15},   ['D'] = {30,17,17,17,17,17,30},
    ['E'] = {31,16,16,30,16,16,31},   ['F'] = {31,16,16,30,16,16,16},
    ['G'] = {15,16,16,23,17,17,15},   ['H'] = {17,17,17,31,17,17,17},
    ['I'] = {14,4,4,4,4,4,14},        ['J'] = {7,2,2,2,2,18,12},
    ['K'] = {17,18,20,24,20,18,17},   ['L'] = {16,16,16,16,16,16,31},
    ['M'] = {17,27,21,21,17,17,17},   ['N'] = {17,25,25,21,19,19,17},
    ['O'] = {14,17,17,17,17,17,14},   ['P'] = {30,17,17,30,16,16,16},
    ['Q'] = {14,17,17,17,21,18,13},   ['R'] = {30,17,17,30,20,18,17},
    ['S'] = {15,16,16,14,1,1,30},     ['T'] = {31,4,4,4,4,4,4},
    ['U'] = {17,17,17,17,17,17,14},   ['V'] = {17,17,17,17,17,10,4},
    ['W'] = {17,17,17,21,21,27,17},   ['X'] = {17,17,10,4,10,17,17},
    ['Y'] = {17,17,10,4,4,4,4},       ['Z'] = {31,1,2,4,8,16,31},
#ifdef BLE_BOOT
    ['a'] = {0,0,14,1,15,17,15},      ['b'] = {16,16,30,17,17,17,30},
    ['c'] = {0,0,15,16,16,16,15},     ['d'] = {1,1,15,17,17,17,15},
    ['e'] = {0,0,14,17,31,16,14},     ['f'] = {6,9,8,28,8,8,8},
    ['g'] = {0,0,15,17,15,1,14},      ['h'] = {16,16,30,17,17,17,17},
    ['i'] = {4,0,12,4,4,4,14},        ['j'] = {2,0,6,2,2,18,12},
    ['k'] = {16,16,18,20,24,20,18},   ['l'] = {12,4,4,4,4,4,14},
    ['m'] = {0,0,26,21,21,17,17},     ['n'] = {0,0,30,17,17,17,17},
    ['o'] = {0,0,14,17,17,17,14},     ['p'] = {0,0,30,17,30,16,16},
    ['q'] = {0,0,15,17,15,1,1},       ['r'] = {0,0,22,25,16,16,16},
    ['s'] = {0,0,15,16,14,1,30},      ['t'] = {8,8,28,8,8,9,6},
    ['u'] = {0,0,17,17,17,19,13},     ['v'] = {0,0,17,17,17,10,4},
    ['w'] = {0,0,17,17,21,21,10},     ['x'] = {0,0,17,10,4,10,17},
    ['y'] = {0,0,17,17,15,1,14},      ['z'] = {0,0,31,2,4,8,31},
    ['!'] = {4,4,4,4,4,0,4},          ['"'] = {10,10,10,0,0,0,0},
    ['#'] = {10,10,31,10,31,10,10},   ['$'] = {4,15,20,14,5,30,4},
    ['%'] = {25,26,2,4,8,11,19},      ['&'] = {12,18,20,8,21,18,13},
    ['\''] = {4,4,8,0,0,0,0},         ['('] = {2,4,8,8,8,4,2},
    [')'] = {8,4,2,2,2,4,8},          ['*'] = {0,4,21,14,21,4,0},
    ['+'] = {0,4,4,31,4,4,0},         [','] = {0,0,0,0,0,4,8},
    ['.'] = {0,0,0,0,0,0,4},          [':'] = {0,0,4,0,0,4,0},
    [';'] = {0,0,4,0,0,4,8},          ['<'] = {1,2,4,8,4,2,1},
    ['='] = {0,0,31,0,31,0,0},        ['>'] = {16,8,4,2,4,8,16},
    ['?'] = {14,17,1,2,4,0,4},        ['@'] = {14,17,23,21,23,16,14},
    ['['] = {14,8,8,8,8,8,14},        ['\\'] = {16,16,8,4,2,1,1},
    [']'] = {14,2,2,2,2,2,14},        ['^'] = {4,10,17,0,0,0,0},
    ['_'] = {0,0,0,0,0,0,31},         ['`'] = {8,4,2,0,0,0,0},
    ['{'] = {2,4,4,8,4,4,2},          ['|'] = {4,4,4,4,4,4,4},
    ['}'] = {8,4,4,2,4,4,8},          ['~'] = {0,0,9,22,0,0,0},
#endif
};

static const char checks[6][32] = {
    "EXIT UEFI BOOT SERVICES",
    "PRIVATE PAGE TABLES AND IDT",
    "RING 3 RETURNED 42",
    "GATE READ BLOCKED",
    "TIMER PREEMPTION",
    "NEW USER CODE RETURNED 43",
};

struct screen {
    volatile u32 *origin;
    u32 stride, format, scale, width, row;
};

static u32 lesser(u32 a, u32 b) { return a < b ? a : b; }

static u32 pixel(u32 rgb, u32 format) {
    if (format == 1) return rgb;  /* BGRx, little endian */
    return ((rgb & 255) << 16) | (rgb & 0xff00) | (rgb >> 16);
}

static void fill(volatile u32 *dst, u32 pitch, u32 w, u32 h, u32 value) {
    for (u32 y = 0; y < h; ++y) {
        for (u32 x = 0; x < w; ++x) dst[x] = value;
        dst += pitch;
    }
}

static void box(const struct screen *s, u32 x, u32 y, u32 w, u32 h, u32 color) {
    u32 k = s->scale;
    volatile u32 *at = s->origin + ((u64)y * s->stride + x) * k;
    fill(at, s->stride, w*k, h*k, pixel(color, s->format));
}

static u32 text(const struct screen *s, u32 x, u32 y, u32 size, u32 color, const char *p) {
    while (*p) {
        const u8 *glyph = font[(u8)*p++];
        for (u32 r = 0; r < 7; ++r)
            for (u32 c = 0; c < 5; ++c)
                if (glyph[r] & (16 >> c))
                    box(s, x + c*size, y + r*size, size, size, color);
        x += size*6;
    }
    return x;
}

static u32 decimal(const struct screen *s, u32 x, u32 y, u64 value) {
    char digits[21];
    u32 i = 20;
    digits[i] = 0;
    do {
        digits[--i] = (char)('0' + value % 10);
        value /= 10;
    } while (value);
    return text(s, x, y, 1, WHITE, digits + i);
}

static void frame(const struct screen *s, const struct boot_info *boot) {
    /* P with a positive charge. */
    box(s, 0, 0, 5, 22, CYAN);
    box(s, 5, 0, 10, 4, CYAN);
    box(s, 5, 9, 10, 4, CYAN);
    box(s, 14, 2, 5, 9, CYAN);
    box(s, 15, 14, 3, 9, GREEN);
    box(s, 12, 17, 9, 3, GREEN);
    u32 x = text(s, 34, 4, 2, WHITE, "POSITRON");
    text(s, x, 4, 2, DIM, " / X86-64");
    text(s, s->width - 166, 4, 2, CYAN, "GATE SELF TEST");
    box(s, 0, 32, s->width, 1, LINE);
    for (u32 i = 0; i <= 6; ++i) box(s, 0, 130 + i*s->row, s->width, 1, LINE);

    u32 y = 145 + 6*s->row;
    x = text(s, 0, y, 1, DIM, "UEFI FREE MEMORY  ");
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
