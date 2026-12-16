/* The live image replaces the display translation unit. Keep the same
 * diagnostic screen available for faults and the initial handoff. */
#define display diagnostic
#include "display.c"
#undef display
#include "program.h"

static int link_visible;

void display(const struct boot_info *boot, u32 stage, u64 detail) {
    /* After all six checks, the link covers the diagnostic screen.
     * Restore those rows before drawing a fatal status over them. */
    if (link_visible && stage == 0)
        diagnostic(boot, 6, 43);
    diagnostic(boot, stage, detail);
}

static void link_hex(const struct screen *s, u32 x, u32 y, u32 scale,
                     u64 value, u32 count) {
    char buf[17];
    buf[count] = 0;
    while (count) {
        buf[--count] = "0123456789ABCDEF"[value & 15];
        value >>= 4;
    }
    text(s, x, y, scale, WHITE, buf);
}

static void link_header(const struct screen *s, u32 session) {
    box(s, 0, 0, 5, 22, CYAN);
    box(s, 5, 0, 10, 4, CYAN);
    box(s, 5, 9, 10, 4, CYAN);
    box(s, 14, 2, 5, 9, CYAN);
    box(s, 15, 14, 3, 9, GREEN);
    box(s, 12, 17, 9, 3, GREEN);
    u32 x = text(s, 34, 4, 2, WHITE, "POSITRON");
    text(s, x, 4, 2, DIM, " / X86-64");
    text(s, s->width - 154, 4, 2, CYAN, "OPERATOR LINK");
    box(s, 0, 32, s->width, 1, LINE);
    text(s, 0, 47, 2, DIM, "SESSION");
    link_hex(s, 0, 72, 4, session, 8);
    text(s, s->width - 46, 47, 2, DIM, "NEXT");
    box(s, 0, 115, s->width, 1, LINE);
}

static void link_number(const struct screen *s, u32 n) {
    char decimal_buf[11];
    u32 i = 10;
    decimal_buf[i] = 0;
    do {
        decimal_buf[--i] = (char)('0' + n % 10);
        n /= 10;
    } while (n);
    box(s, s->width - 236, 72, 236, 28, BG);
    text(s, s->width - (10-i)*24 + 4, 72, 4, GREEN, decimal_buf + i);
}

static void link_guide(const struct screen *s, u32 y) {
    static const char names[8][6] = {"SET", "ADD", "XOR", "FAULT", "SPIN", "PARK", "LOAD", "RUN"};
    box(s, 0, y-14, s->width, 1, LINE);
    u32 k = s->width >= 600 ? 2 : 1;
    u32 extra = s->width - 45*6*k;
    u32 x = 0;
    for (u32 i = 0; i < 8; i++) {
        char n[2] = {'1'+i, 0};
        x = text(s, x, y, k, CYAN, n);
        x = text(s, x+6*k, y, k, DIM, names[i]);
        x += ((i+1)*extra)/7 - (i*extra)/7;
    }
}

static void link_status(const struct screen *s, u32 op, u64 value, u32 state) {
    static const char operation[9][6] = {"BOOT", "SET", "ADD", "XOR", "FAULT", "SPIN", "PARK", "LOAD", "RUN"};
    static const char status[7][16] = {
        "READY", "RETURNED", "FAULT RECOVERED", "TIMER PREEMPTED", "PARKED", "CODE REJECTED", "LOADED"
    };
    box(s, 0, 132, s->width, 47, BG);
    text(s, 0, 132, 2, DIM, "VALUE / HEX");
    link_hex(s, 0, 158, 3, value, 16);
    u32 right = s->width-214;
    text(s, right, 132, 2, state == 5 ? RED : GREEN, status[state]);
    text(s, right + 108, 158, 3, CYAN, operation[op]);
    box(s, 0, 196, s->width, 1, LINE);
    box(s, 0, 210, s->width, 62, BG);
    if (state == 4) {
        text(s, 0, 226, 3, GREEN, "POWER OFF TO EXIT");
        return;
    }
    text(s, s->width-202, 225, 2, DIM, "BACKSPACE  DELETE");
    text(s, s->width-202, 249, 2, DIM, "ENTER      SUBMIT");
}

static void link_entry(const struct screen *s, const u8 *data, u32 digits, u32 state) {
    box(s, 0, 210, 226, 62, BG);
    char n[2] = {0};
    if (digits > 8) {
        for (u32 i = 0; i < digits; ++i) {
            n[0] = '0' + data[i];
            text(s, (i%16)*12 + (i%16)/4*10, 210 + (i/16)*16, 2, WHITE, n);
        }
        return;
    }
    text(s, 0, 210, 2, DIM, state == 5 ? "RETRY CODE" : "OPERATOR CODE");
    for (u32 i = 0; i < 8; ++i) {
        u32 x = 24*i + (i >= 4 ? 24 : 0);
        box(s, x, 269, 20, 2, i == digits ? CYAN : LINE);
        if (i < digits) {
            n[0] = '0' + data[i];
            text(s, x, 233, 4, WHITE, n);
        }
    }
}

void link_screen(const struct boot_info *boot, u32 session, u32 sequence,
                 u32 op, u64 value, u32 state, const u8 *entry, u32 digits, int radio) {
    static u64 previous_fb, previous_value;
    static u32 previous_session, previous_sequence, previous_op, previous_state;
    if (!boot->framebuffer || boot->format > 1 || boot->stride < boot->width ||
        boot->width < 640 || boot->height < 480 || op > 8 || state > 6 || digits > MAX_DIGITS)
        return;
    u32 k = lesser(boot->width/512, boot->height/360);
    u32 width = lesser(boot->width/k - 32, 656);
    u32 height = lesser(boot->height/k - 32, 416);
    u32 left = (boot->width - k*width)/2;
    u32 top = (boot->height - k*height)/2;
    volatile u32 *fb = (volatile u32 *)boot->framebuffer;
    struct screen s = {fb + (u64)top*boot->stride + left, boot->stride, boot->format,
                       k, width, 0};

    /* A session has one fixed GOP mode. A keystroke only redraws the input. */
    int fresh = previous_fb != boot->framebuffer || previous_session != session;
    if (fresh) {
        link_visible = 1;
        fill(fb, boot->stride, boot->width, boot->height, pixel(BG, boot->format));
        link_header(&s, session);
        const char *files[] = {"MISSING", "INVALID", "PARSED"};
        u32 y = 274 + (height-319)/2;
        u32 x = text(&s, 0, y, 1, DIM, radio ? "PCI 8086 7E40" : "NO PCI MATCH");
        x = text(&s, x+18, y, 1, DIM, boot->wifi == 2 ? "UEFI WIFI II" :
                 boot->wifi == 1 ? "UEFI WIFI I" : "UEFI WIFI NONE");
        x = text(&s, x+18, y, 1, DIM, "FW 89 ");
        x = text(&s, x, y, 1, CYAN, files[boot->firmware]);
        x = text(&s, x+18, y, 1, DIM, "PNVM ");
        text(&s, x, y, 1, CYAN, files[boot->pnvm]);
        link_guide(&s, height-24);
        previous_fb = boot->framebuffer;
        previous_session = session;
    }
    if (fresh || previous_sequence != sequence) {
        link_number(&s, sequence);
        previous_sequence = sequence;
    }
    if (fresh || previous_op != op || previous_state != state || previous_value != value) {
        link_status(&s, op, value, state);
        previous_op = op;
        previous_state = state;
        previous_value = value;
    }
    if (state != 4)
        link_entry(&s, entry, digits, state);
}
