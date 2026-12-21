/* Same font and colours as the portable map. Only firmware BLT is
 * required. Draw on a bounded surface and present complete frames. */
#include "input.h"
#define BLE_BOOT
#include "../../gate/x86/draw.h"

enum { W = 640, H = 360, PANEL = 0x0b2131, FOCUS = 0x10374a, AMBER = 0xffca75 };
static u32 canvas[H * W], previous[H * W], row[16384];
static const struct screen view = {.origin = canvas, .stride = W, .scale = 1, .format = 1};
static const char *const sources[] = {"", "Touchpad", "USB mouse", "Relative", "Absolute"};
static const char *const paths[] = {"", "HID I/O", "USB BOOT", "FIRMWARE", "FIRMWARE"};
static const char *const steps[] = {
    "Rest the pointer", "Move right", "Move down",        "Click twice",  "Hold, then release",
    "Move left",        "Move up",    "Click the target", "Check passed", "No assignment"};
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
    ""};
static const char *const reasons[] = {
    "",
    "No movement reports. Check the source or try a different path.",
    "Too few samples. Try a longer, slower stroke.",
    "No unique axes. Try straighter strokes on the same device.",
    "The new movement disagreed with the assignment or was too short.",
    "Button unclear or pressed during a direction check.",
    "Source lost, report changed or input queue interrupted.",
    "Too many reports in one step. Restart the trial."};

static void rect(int x, int y, int w, int h, u32 color) {
    box(&view, x, y, w, h, color);
}
static int small(int x, int y, u32 ink, const char *s) {
    return text(&view, x, y, 1, ink, s);
}
static int big(int x, int y, u32 ink, const char *s) {
    return text(&view, x, y, 2, ink, s);
}
static int number(int x, int y, const char *name, unsigned n) {
    return decimal(&view, small(x, y, DIM, name), y, n);
}

static void menu(const struct session *s) {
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
    int x = number(20, 267, "HID I/O  ", s->survey.candidates);
    x = number(x + 22, 267, "I2C I/O  ", s->survey.i2c);
    small(x + 22, 267, DIM,
          s->survey.incomplete ? "PARTIAL INVENTORY" : "INTERFACES REPORTED BY FIRMWARE");
    if (s->notice)
        small(20, 291, AMBER, s->notice);
    else if (!s->survey.found[TOUCH])
        small(20, 291, AMBER, "Raw pad unavailable. A firmware or USB result counts separately.");
    else
        small(20, 291, GREEN, "Touchpad descriptor found. Motion still needs checking.");
    small(20, 332, CYAN, "1-4  CHOOSE");
    small(150, 332, WHITE, "R  RESCAN");
    small(500, 332, WHITE, "ESC  OPEN MAP");
}

static void field(const struct trial *t, unsigned x, const char *label, int i, int sign) {
    x = small(x, 199, DIM, label);
    if (i < 0) {
        small(x, 199, DIM, "?");
        return;
    }
    struct field f = t->layout.field[i];
    x = decimal(&view, x, 199, f.bit);
    x = small(x, 199, DIM, " / ");
    x = decimal(&view, x, 199, f.width);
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
    big(40, 104, p == STOPPED ? AMBER : p == PASSED ? GREEN : WHITE, steps[p]);
    small(40, 138, WHITE, p == STOPPED ? reasons[t->reason] : prompts[p]);
    if (p == TARGET)
        goal(t);
    else {
        x = number(40, 171, "REPORTS  ", t->total);
        x = number(x + 24, 171, "BYTES  ", t->layout.bytes);
        x = number(x + 24, 171, "CANDIDATES  ", t->layout.count);
        x = number(x + 24, 171, "EXTRA CUES  ", t->extra);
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
            decimal(&view, x, 268, t->samples[i]);
        }
    }
    if (p != TARGET && p != STOPPED)
        small(20, 332, CYAN, p == PASSED ? "ENTER  OPEN MAP" : "ENTER  WHEN DONE");
    small(250, 332, WHITE, "R  NEW TRIAL");
    small(500, 332, WHITE, "ESC  CANCEL");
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
    unsigned k = lesser(w / W, h / H), left = (w - W * k) / 2, top = (h - H * k) / 2;
    u32 bg = BG;
    if (fresh && g->blt(g, &bg, 0, 0, 0, 0, 0, w, h, 0)) return 0;
    rect(0, 0, W, H, BG);
    rect(20, 14, 5, 16, CYAN);
    big(36, 15, WHITE, "POSITRON");
    small(156, 19, CYAN, "INPUT LAB   /   " PORTABLE_VERSION);
    small(494, 19, GREEN, "UNTRAINED   RAM ONLY");
    rect(20, 42, 600, 1, LINE);
    rect(20, 317, 600, 1, LINE);
    if (s->source)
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
