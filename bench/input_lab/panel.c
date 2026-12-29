/* Same font and colours as the portable map. Only firmware BLT is
 * required. Draw on a bounded surface and present complete frames. */
#include "input.h"
enum {
    BG = 0x071521,
    LINE = 0x1c3446,
    WHITE = 0xeff7ff,
    DIM = 0x91aabf,
    CYAN = 0x61ddeb,
    GREEN = 0x60e6ad
};

enum { W = 640, H = 360, PANEL = 0x0b2131, FOCUS = 0x10374a, AMBER = 0xffca75 };
static u32 canvas[H * W], previous[H * W], row[16384];
static const struct screen *view;
static const char *const sources[] = {"", "Touchpad", "USB mouse", "Relative", "Absolute"};
static const char *const paths[] = {"", "HID I/O", "USB I/O", "FIRMWARE", "FIRMWARE"};
static const char *const steps[] = {
    "Rest the pointer", "Move right", "Move down",        "Click twice",  "Hold, then release",
    "Move left",        "Move up",    "Click the target", "Check passed", "No assignment",
    [SWEEP_X] = "Right and back", [SWEEP_Y] = "Down and back"};
static const char *const prompts[] = {
    "Leave the device still for a moment. Release all buttons.",
    "Make one long stroke to the right. Stop before pressing Enter.",
    "Make one long stroke down. Stop before pressing Enter.",
    "Stay still. Press and release the primary button twice.",
    "Click unclear. Hold the primary button for two seconds, then release.",
    "Mapping frozen. Make one long stroke to the left.",
    "Mapping frozen. Make one long stroke up.",
    "Move the dot into the box. Press and release inside it.",
    "Both directions and a new click matched. Take a photo before leaving.",
    "",
    [SWEEP_X] = "Slide right, then left to the start. Use one long stroke each way.",
    [SWEEP_Y] = "Slide down, then up to the start. Use one long stroke each way."};
static const char *const reasons[] = {
    "",
    "No movement reports. Check the source or try a different path.",
    "Too few samples. Try a longer, slower stroke.",
    "No unique axes. Try straighter strokes on the same device.",
    "The new movement disagreed with the assignment or was too short.",
    "Button unclear or pressed during a direction check.",
    "Source lost, report changed or input queue interrupted.",
    "Report limit reached. Restart the trial.",
    "The return stroke could not isolate one axis. No mapping installed."};

static void rect(int x, int y, int w, int h, u32 color) {
    sink->rect(view, x, y, w, h, color);
}
static int small(int x, int y, u32 ink, const char *s) {
    return sink->label(view, x, y, 1, ink, s);
}
static int big(int x, int y, u32 ink, const char *s) {
    return sink->label(view, x, y, 2, ink, s);
}
static int number(int x, int y, const char *name, unsigned n) {
    return sink->digits(view, small(x, y, DIM, name), y, n);
}

static int hex(int x, int y, u64 value, unsigned width) {
    char digits[17];
    for (unsigned i = width; i; i--, value >>= 4) digits[i - 1] = "0123456789ABCDEF"[value & 15];
    digits[width] = 0;
    return small(x, y, WHITE, digits);
}

static int managed(void) {
    return sink && sink->peer && sink->peer->development;
}
static const char *exit_label(void) {
    if (io->borrowed()) return "ESC  RETURN MOUSE";
    return managed() ? "ESC  DASHBOARD" : "ESC  OPEN MAP";
}
static void info(int y) {
    if (!io->reply->step) return;
    int x = small(20, y, AMBER, io->reply->step);
    if (io->reply->ownership) x = small(x + 14, y, CYAN, io->reply->ownership);
    x = hex(small(x + 14, y, DIM, "EFI "), y, io->reply->status, 16);
    hex(small(x + 14, y, DIM, "DETAIL "), y, io->reply->detail, 8);
}

static void route(const struct route *r, unsigned i, int y) {
    rect(20, y, 600, 82, PANEL);
    int x = number(32, y + 12, "I2C ENDPOINT  ", i + 1);
    if (!r->available) {
        small(x + 16, y + 12, AMBER, "INCOMPLETE RECORD");
        return;
    }
    small(x + 16, y + 12, CYAN, r->ownership);
    x = hex(small(272, y + 12, DIM, "INDEX  "), y + 12, r->index, 8);
    hex(small(x + 20, y + 12, DIM, "REVISION  "), y + 12, r->revision, 8);
    y += 35;
    x = hex(small(32, y, DIM, "DEVICE GUID  "), y, r->id.a, 8);
    x = hex(small(x, y, DIM, "-"), y, r->id.b, 4);
    x = hex(small(x, y, DIM, "-"), y, r->id.c, 4);
    for (unsigned j = 0; j < 8; ++j) {
        if (!j || j == 2) x = small(x, y, DIM, "-");
        x = hex(x, y, r->id.d[j], 2);
    }
    if (r->pci) {
        x = hex(small(x + 24, y, DIM, "LAST PCI NODE  "), y, (r->pci >> 8) & 31, 2);
        hex(small(x, y, DIM, "."), y, r->pci & 7, 1);
    }
    y += 24;
    if (!r->matches)
        small(32, y, DIM, "No matching catalog record.");
    else if (r->matches != 1)
        number(32, y, "AMBIGUOUS   /   MATCHES  ", r->matches);
    else {
        x = number(32, y, "CATALOG  ", r->bus);
        x = number(x + 20, y, "BUS CONFIG  ", r->configuration);
        if (r->addresses == 1)
            hex(small(x + 20, y, DIM, "ADDRESS  0x"), y, r->address, 8);
        else
            small(x + 20, y, AMBER, "NO UNIQUE ADDRESS");
    }
}

static void details(const struct session *s) {
    const struct survey *f = &s->survey;
    unsigned first = (s->detail - 1) * 2;
    big(20, 54, WHITE, "Firmware records");
    int x = number(259, 57, "I2C  ", f->i2c);
    x = number(x + 16, 57, "CATALOGS  ", f->catalogs);
    x = number(x + 16, 57, "REL  ", f->found[SIMPLE]);
    number(x + 16, 57, "ABS  ", f->found[ABSOLUTE]);
    small(20, 82, f->partial || f->shown < f->i2c ? AMBER : DIM,
          f->partial || f->shown < f->i2c
              ? "Partial inventory. No I2C requests sent."
              : "Metadata only. Addresses do not identify a touchpad. No I2C requests sent.");
    for (unsigned i = first; i < first + 2 && i < f->shown; ++i)
        route(&f->route[i], i, 105 + 89 * (i - first));
    if (!f->i2c) small(20, 150, DIM, "No I2C I/O interfaces reported.");
    info(293);
    small(20, 332, CYAN, first + 2 < f->shown ? "I  MORE" : "I  BACK");
    small(137, 332, WHITE, "R  RESCAN");
    small(500, 332, WHITE, exit_label());
}

static void menu(const struct session *s) {
    if (s->plug) {
        big(20, 55, WHITE, "Plug in one USB mouse");
        small(20, 81, DIM, "Keep it still. The trial starts at REST when a new mouse is ready.");
        rect(20, 115, 600, 114, PANEL);
        rect(20, 115, 3, 114, CYAN);
        big(40, 139, CYAN, "Waiting for a new connection");
        small(40, 180, WHITE, "Firmware may keep the mouse. No other driver will be stopped.");
        small(20, 291, DIM, "This request expires. Press W to try again after it closes.");
        small(20, 332, CYAN, "R  CANCEL");
        small(340, 332, CYAN, "T  TRACE");
        small(500, 332, WHITE, exit_label());
        return;
    }
    big(20, 55, WHITE, "Choose one input");
    small(20, 81, DIM,
          "Try the built-in pad with external pointers unplugged. Press a number to start.");
    for (unsigned i = TOUCH; i < SOURCES; ++i) {
        int x = 20 + ((i - 1) % 2) * 305, y = 107 + ((i - 1) / 2) * 75;
        unsigned count = s->survey.found[i];
        u32 ink = count ? CYAN : DIM;
        rect(x, y, 295, 65, count ? FOCUS : PANEL);
        rect(x, y, 3, 65, ink);
        char key[] = {(char)('0' + i), 0};
        big(x + 14, y + 12, ink, key);
        big(x + 42, y + 12, WHITE, sources[i]);
        small(x + 42, y + 41, DIM, i <= USB_RAW ? "RAW REPORTS" : "DECODED BY FIRMWARE");
        const char *state = !count                      ? "UNAVAILABLE"
                            : count > 1 && i <= USB_RAW ? "MULTIPLE"
                                                        : "REPORTED";
        small(x + 211, y + 41, ink, state);
    }
    if (io->reply->step && s->notice)
        info(267);
    else {
        int x = number(20, 267, "HID I/O  ", s->survey.candidates);
        x = number(x + 22, 267, "I2C I/O  ", s->survey.i2c);
        small(x + 22, 267, DIM,
              s->survey.incomplete ? "PARTIAL INVENTORY" : "INTERFACES REPORTED BY FIRMWARE");
    }
    if (s->notice)
        small(20, 291, *io->returned == RETURNED ? GREEN : AMBER, s->notice);
    else if (!s->survey.found[TOUCH])
        small(20, 291, AMBER, "Raw pad unavailable. A firmware or USB result counts separately.");
    else
        small(20, 291, GREEN, "Touchpad descriptor found. Motion still needs checking.");
    small(20, 332, CYAN, "1-4  CHOOSE");
    small(235, 332, WHITE, "I  INFO");
    if (!s->survey.found[USB_RAW]) small(409, 332, CYAN, "W  PLUG IN");
    small(340, 332, CYAN, "T  TRACE");
    small(137, 332, WHITE, "R  RESCAN");
    small(500, 332, WHITE, exit_label());
}

static void field(const struct trial *t, unsigned x, const char *label, int i, int sign) {
    x = small(x, 199, DIM, label);
    if (i < 0) {
        small(x, 199, DIM, "?");
        return;
    }
    struct field f = t->layout.field[i];
    x = sink->digits(view, x, 199, f.bit);
    x = small(x, 199, DIM, " / ");
    x = sink->digits(view, x, 199, f.width);
    if (sign < 0) small(x + 6, 199, CYAN, "INV");
}

static void goal(const struct trial *t) {
    int x = W / 2, y = 230;
    rect(x - BOUND_X - 6, y - BOUND_Y - 6, 2 * BOUND_X + 12, 2 * BOUND_Y + 12, BG);
    rect(x + GOAL_X, y + GOAL_Y, GOAL_W, GOAL_H, t->armed ? GREEN : CYAN);
    rect(x + GOAL_X + 2, y + GOAL_Y + 2, GOAL_W - 4, GOAL_H - 4, FOCUS);
    small(x + GOAL_X + 24, y + GOAL_Y + 15, WHITE, t->armed ? "RELEASE" : " CLICK");
    x += t->cursor.x;
    y += t->cursor.y;
    rect(x - 4, y - 4, 9, 9, BG);
    rect(x - 3, y - 3, 7, 7, t->cursor.down ? GREEN : WHITE);
}

static void page(const struct session *s) {
    const struct trial *t = &s->trial;
    unsigned p = t->stage;
    int x = small(20, 56, CYAN, paths[s->source]);
    x = small(x + 11, 56, WHITE, sources[s->source]);
    small(x + 21, 56, s->source <= USB_RAW ? GREEN : AMBER,
          s->source <= USB_RAW ? "RAW REPORTS" : "DECODED INPUT ONLY");
    const char *status = p <= HOLD     ? "CALIBRATING"
                         : p <= TARGET ? "CHECKING"
                         : p == PASSED ? "VERIFIED"
                                       : "REJECTED";
    small(539, 56, p == PASSED ? GREEN : p == STOPPED ? AMBER : CYAN, status);
    rect(20, 81, 600, 222, PANEL);
    for (unsigned i = 0; i <= TARGET; ++i)
        rect(20 + 75 * i, 81, 72, 3,
             p == STOPPED             ? LINE
             : i == p                 ? CYAN
             : i == HOLD && !t->extra ? LINE
             : i < p                  ? GREEN
                                      : LINE);
    big(40, 104, p == STOPPED ? AMBER : p == PASSED ? GREEN : WHITE, steps[cue(t)]);
    small(40, 138, WHITE, p == STOPPED ? reasons[t->reason] : prompts[cue(t)]);
    if (t->probe) {
        unsigned axis = t->probe - SWEEP_X;
        x = number(40, 174, axis ? "VERTICAL CANDIDATES   " : "HORIZONTAL CANDIDATES   ",
                   t->choices[axis]);
        number(x + 32, 174, "NEW REPORTS   ", t->sweeps[axis]);
        rect(40, 200, 560, 1, LINE);
        small(40, 225, CYAN, "Which field changes direction on the way back?");
        small(40, 249, WHITE, "A distance counter can keep growing. The pointer should reverse.");
        small(40, 273, DIM, "Stop moving before pressing Enter on this computer.");
    } else if (p == TARGET)
        goal(t);
    else {
        x = number(40, 171, "REPORTS  ", t->total);
        x = number(x + 24, 171, "BYTES  ", t->layout.bytes);
        x = number(x + 24, 171, "CANDIDATES  ", t->layout.count);
        x = number(x + 24, 171, "EXTRA CUES  ", t->extra + !!t->sweeps[0] + !!t->sweeps[1]);
        if (t->layout.id) number(x + 24, 171, "ID  ", t->layout.id);
        field(t, 40, "X BIT / WIDTH   ", t->axis[0], t->sign[0]);
        field(t, 230, "Y BIT / WIDTH   ", t->axis[1], t->sign[1]);
        field(t, 420, "BUTTON   ", t->button, 1);
        rect(40, 225, 560, 1, LINE);
        static const char *const names[] = {"REST", "RIGHT", "DOWN", "CLICK",
                                            "HOLD", "LEFT",  "UP",   "TARGET"};
        for (unsigned i = 0; i <= TARGET; ++i) {
            x = 40 + 70 * i;
            small(x, 244, p == i ? CYAN : DIM, names[i]);
            sink->digits(view, x, 268, t->samples[i]);
        }
    }
    if (p == STOPPED) info(307);
    if (p != TARGET && p != STOPPED)
        small(20, 332, CYAN, p == PASSED ? "ENTER  OPEN MAP" : "ENTER  WHEN DONE");
    small(218, 332, WHITE, io->borrowed() ? "R  RETURN MOUSE" : "R  NEW TRIAL");
    small(363, 332, CYAN, "T  TRACE");
    small(500, 332, WHITE, managed() ? exit_label() : "ESC  CANCEL");
}

static void monitor(const struct session *s) {
    static u8 grid[37][37];
    const struct stream *a = &trace.stream;
    if (sink) {
        u8 frame[FRAME];
        sink->encode(a, s->page * CHUNK, frame);
        optical(frame, grid);
        rect(20, 58, 225, 225, 0xffffff);
        for (unsigned y = 0; y < 37; ++y)
            for (unsigned x = 0; x < 37; ++x)
                if (grid[y][x] & 1) rect(40 + 5 * x, 78 + 5 * y, 5, 5, 0);
    } else
        small(20, 165, AMBER, "No output service");
    int x = number(20, 297, "QR FRAME  ", s->page + 1);
    x = number(x, 297, " / ", (a->size + CHUNK - 1) / CHUNK);
    small(x + 18, 297, a->done == 2 ? AMBER : GREEN,
          a->done == 2 ? "TRUNCATED"
          : a->done    ? "FINAL"
                       : "LIVE");
    big(264, 57, WHITE, "Input trace");
    hex(small(476, 62, DIM, "TRIAL  "), 62, a->id, 8);
    x = small(264, 88, CYAN, trace.source ? sources[trace.source] : "Discovery");
    const char *action = s->plug        ? "Waiting for plug"
                         : s->source    ? steps[cue(&s->trial)]
                         : trace.source ? "Could not start"
                                        : "Choose 1-4";
    small(x + 14, 88, s->notice || a->cue == STOPPED ? AMBER : WHITE, action);
    rect(264, 108, 356, 102, PANEL);
    if (io->reply->step) {
        x = small(274, 120, CYAN, io->reply->step);
        if (io->reply->ownership) small(x + 14, 120, WHITE, io->reply->ownership);
        x = hex(small(274, 142, DIM, "EFI  "), 142, io->reply->status, 16);
        hex(small(x + 14, 142, DIM, "DETAIL  "), 142, io->reply->detail, 8);
    } else {
        x = number(274, 120, "HID I/O  ", s->survey.candidates);
        x = number(x + 20, 120, "I2C I/O  ", s->survey.i2c);
        number(x + 20, 120, "USB MICE  ", s->survey.found[USB_RAW]);
        small(274, 142, DIM,
              s->notice ? "No unique available source." : "Inventory only. No input selected.");
    }
    x = number(274, 164, "REPORTS  ", s->trial.total);
    number(x + 20, 164, "EMPTY POLLS  ", a->idle);
    x = small(274, 186, DIM, "LAST  ");
    if (!trace.last.bytes) small(x, 186, DIM, "No report");
    for (unsigned i = 0; i < trace.last.bytes && i < 14; ++i)
        x = hex(x, 186, trace.last.data[i], 2) + 6;
    if (trace.last.bytes > 14) small(x, 186, DIM, "...");
    if (!s->source)
        small(264, 223, DIM, "Firmware handles alone do not prove a connection.");
    else if (s->trial.stage == STOPPED)
        small(264, 223, AMBER,
              !s->trial.total ? "No samples reached the rule."
                              : "T  See why this attempt stopped.");
    else if (s->source >= SIMPLE) {
        x = number(264, 223, "WAIT  ", io->reply->waiting);
        x = number(x + 10, 223, "STILL  ", io->reply->still);
        number(x + 10, 223, "ERRORS  ", io->reply->errors);
    } else
        small(264, 223, DIM, "Received bytes after report ID removal. T for the task.");
    rect(264, 245, 356, 1, LINE);
    static const char *const names[] = {"NET ", "PXE ", "WIFI ", "BT ", "BLE ", "DBC "};
    x = 264;
    for (int i = 0; i < LINKS; ++i) {
        x = small(x, 260, DIM, names[i]);
        unsigned count = s->survey.links[i];
        x = (count >= 10 ? small(x, 260, AMBER, count == 255 ? "?" : "+")
                         : sink->digits(view, x, 260, count)) +
            15;
    }
    small(264, 281, CYAN, "Control is limited to source, next cue and restart.");
    small(264, 298, DIM,
          s->linked ? "Press L to end control. Esc leaves the lab."
          : sink->peer && sink->peer->active
              ? "Radio on. B stops it. Counts above are firmware only."
              : "Leave USB off unless a trusted peer is connected.");
    small(20, 332, CYAN, "T  BACK");
    small(112, 332, WHITE, s->paused ? "SPACE  NEXT FRAME" : "SPACE  HOLD FRAME");
    if (!managed())
        small(264, 332, s->linked ? AMBER : CYAN, s->linked ? "L  END USB" : "L  ENABLE USB");
    small(500, 332, WHITE, exit_label());
}

int render(struct system *host, const struct session *s, int fresh) {
    static const struct guid graphics_id = {
        0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};
    struct services *bs = host->bs;
    struct graphics *g = interface(bs, host->out_handle, &graphics_id);
    if (!g || !g->blt) g = interface(bs, 0, &graphics_id);
    if (!g || !g->blt || !g->mode || !g->mode->info ||
        g->mode->info_size < sizeof(struct mode_info))
        return 0;
    unsigned w = g->mode->info->width, h = g->mode->info->height;
    if (w < W || h < H || w > 16384 || h > 16384) return 0;
    if (!sink || !(view = sink->surface(canvas, W))) return 0;
    unsigned k = sink->min(w / W, h / H), left = (w - W * k) / 2, top = (h - H * k) / 2;
    u32 bg = BG;
    if (fresh && g->blt(g, &bg, 0, 0, 0, 0, 0, w, h, 0)) return 0;
    rect(0, 0, W, H, BG);
    rect(20, 14, 5, 16, CYAN);
    big(36, 15, WHITE, "POSITRON");
    small(156, 19, CYAN, "INPUT LAB   /   " PORTABLE_VERSION);
    if (s->linked)
        small(442, 19, AMBER, "USB CONTROL ON    L  STOP");
    else if (s->link_error)
        small(401, 19, AMBER, s->link_error);
    else if (sink && sink->peer)
        small(404, 19, sink->peer->active ? CYAN : AMBER, sink->peer->label);
    else
        small(494, 19, GREEN, "UNTRAINED   RAM ONLY");
    rect(20, 42, 600, 1, LINE);
    rect(20, 317, 600, 1, LINE);
    if (s->watching)
        monitor(s);
    else if (s->detail)
        details(s);
    else if (s->source)
        page(s);
    else
        menu(s);
    for (unsigned y = 0; y < H; ++y) {
        int dirty = fresh;
        for (unsigned x = y * W; x < (y + 1) * W; ++x) {
            dirty |= previous[x] != canvas[x];
            previous[x] = canvas[x];
        }
        if (!dirty) continue;
        for (unsigned x = 0; x < W; ++x)
            for (unsigned j = 0; j < k; ++j) row[k * x + j] = canvas[y * W + x];
        for (unsigned j = 0; j < k; ++j)
            if (g->blt(g, row, 2, 0, 0, left, top + k * y + j, W * k, 1, 0)) return 0;
    }
    return 1;
}
