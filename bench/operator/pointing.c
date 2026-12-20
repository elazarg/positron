/* Synthetic transfers into the ordinary dashboard, entirely in host RAM.
 * Stdin holds a font and a packed scene. There are no live device handles.
 * Keep the clock deterministic and skip machine discovery and START. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#ifdef NDEBUG
#error The native measurement requires assertions.
#endif
#define POS_VERSION 13
#include "ble/seed.h"
static u64 instant = 1000000;
#define ticks() instant
#include "touch/workspace.c"

enum { X0 = 26, Y0 = 166, CLOCK = 1000 };
_Alignas(16) static u32 fb[1080][1920], image[(USB_SCRATCH + PAGES*4096)/4];
static struct boot_info mock;
static struct diagnostics diagnostics;
static struct pad_info inventory;
static struct service api = {.clock = CLOCK, .hardware = &inventory};
static u8 glyphs[128*7];
static u32 mouse_epoch, touch_epoch, packet, finger = 100, pressed;
static int connected = 1, sensing = 1;

/* Mock the two transfer boundaries, including the driver's report count.
 * Neither service has a real bus or an address to dereference. */
u32 wired(u64 base, u32 op, u32 *state) {
    assert(!base && state == device);
    if (op == 1) {
        assert(connected);
        mouse_epoch++;
        state[0] = 2;
        state[3] = 0;
        return 0;
    }
    assert(op == 2);
    if (!connected) { state[0] = 11; return 0; }
    if (packet) state[3]++;
    return packet;
}

u32 dw_transfer(volatile u32 *base, u32 *cmd, u32 n, u8 *out) {
    assert(!base && n == 64 && cmd[0] == 0x2c);
    if (!sensing) return 7;
    memset(out, 0, n);
    put(out, 32);
    out[2] = out[3] = 3;
    put(out+4, finger);
    put(out+6, 100);
    out[30] = 1;
    out[31] = pressed;
    return 0;
}

static void attach_pad(void) {
    sensing = 1;
    touch_epoch++;
    pad[0] = 4;
    pad[1] = pad[3] = 0;
    sample();  /* Anchor a new contact. */
}

static void setup(void) {
    mock.framebuffer = (u64)fb;
    mock.stride = 1920;
    mock.format = 1;
    mock.image_size = sizeof(image);
    screen = &mock;
    assert(!panels((u64)image));
    scene = cache->upload;
    wifi = (void *)(cache+1);
    link = &diagnostics;
    diagnostics.phase[0] = 'O';
    diagnostics.pci[0][0] = 0xa36d8086;
    perf.tsc_khz = CLOCK;
    reset_focus();
    requested_mode = 3;
    start_mouse();
    attach_pad();
    assert(fread(glyphs, 1, sizeof(glyphs), stdin) == sizeof(glyphs));
    font = glyphs;
    u8 header[6], body[128];
    assert(fread(header, 1, 6, stdin) == 6 && !update_screen(10, header, 6));
    for (u32 i = 0; i < total; i += 128) {
        u32 n = total-i < 128 ? total-i : 128;
        assert(fread(body, 1, n, stdin) == n && !update_screen(256+i, body, n));
    }
    assert(!positron(&api, ACTION, 11, NULL, 0));
    assert(!positron(&api, KEY, '2', NULL, 0));
    pad[4] = X0-9;
    pad[5] = Y0;
}

/* Scan only rendered pixels. No reads of pad, source, button, focus or the
 * renderer's clean-surface cache. All four physical pixels must agree. */
static u32 pixel_at(int x, int y) {
    const u32 *p = &fb[40+2*y][2*x];
    assert(*p == p[1] && *p == p[1920] && *p == p[1921]);
    return *p;
}

static u32 fingerprint(int x, int y, int width, int height) {
    u32 hash = 2166136261U;
    for (int j = y; j < y+height; j++)
        for (int i = x; i < x+width; i++)
            hash = (hash ^ pixel_at(i, j)) * 16777619U;
    return hash;
}

static void view(u32 clean) {
    const u32 dark = 0x040e16, white = 0xe1f5ff, green = 0x70f5bf;
    u32 found = 0;
    int dx = 0, dy = 0;
    for (int y = 159; y <= 186; y++) for (int x = 23; x <= 145; x++) {
        u32 tip = pixel_at(x,y);
        if ((tip == white || tip == green) &&
            pixel_at(x,y+1) == dark && pixel_at(x+1,y+1) == dark &&
            pixel_at(x,y+9) == dark && pixel_at(x+9,y+9) == dark &&
            pixel_at(x+4,y+9) == tip && pixel_at(x+10,y+10) == dark) {
            assert(!found);
            found = tip;
            dx = x-X0;
            dy = y-Y0;
        }
    }
    printf("{\"offset\":");
    if (found) printf("[%d,%d]", dx, dy);
    else {
        assert(fingerprint(23,159,133,44) == clean);
        printf("null");
    }
    printf(",\"ink\":\"%s\",\"panel\":\"%08x\"}",
           !found ? "absent" : found == white ? "white" : "green",
           fingerprint(446,403,160,88));
}

static void controller(void) {
    u32 mouse[4], counters[11], page[32];
    struct { struct pad_info info; u32 pad[14]; } touch;
    assert(positron(&api, REPORT, 18, (u8 *)mouse, 0) == sizeof(mouse));
    assert(positron(&api, REPORT, 2, (u8 *)&touch, 0) == sizeof(touch));
    assert(positron(&api, REPORT, 20, (u8 *)counters, 0) == sizeof(counters));
    assert(positron(&api, REPORT, 17, (u8 *)page, 0) == 16 + sizeof(perf));
    printf("{\"mouse\":[%u,%u],\"touchpad\":[%u,%u],\"offset\":[%d,%d],"
           "\"commits\":%u,\"cancellations\":%u,\"armed\":%s,\"selection\":[%u,%u,%u]}",
           mouse_epoch, mouse[3], touch_epoch, touch.pad[3],
           (int)touch.pad[4]-X0, (int)touch.pad[5]-Y0, counters[2], counters[3],
           focus.armed ? "true" : "false", counters[0], counters[1], page[4+13]);
}

enum action { IDLE, M_MOVE, T_MOVE, M_DOWN, M_UP, T_DOWN, T_UP };
enum control { ORDINARY, REMOVE, REATTACH, STOP_PAD, START_PAD, NO_VIEW, NO_LINK, RESET };
static const struct { enum action event; enum control control; } windows[] = {
    {IDLE}, {M_MOVE}, {M_MOVE}, {T_MOVE}, {T_MOVE}, {IDLE},
    {M_DOWN}, {M_UP}, {T_DOWN}, {T_UP},
    {M_DOWN}, {IDLE, REMOVE}, {M_UP}, {T_MOVE}, {M_MOVE}, {T_MOVE},
    {IDLE, REATTACH}, {M_UP}, {M_MOVE},
    {IDLE, STOP_PAD}, {T_MOVE}, {M_MOVE}, {IDLE, START_PAD}, {T_MOVE},
    {M_MOVE, NO_VIEW}, {IDLE}, {T_MOVE, NO_LINK}, {IDLE},
    {M_MOVE, RESET}, {M_MOVE}, {T_DOWN}, {T_UP}
};

static void step_input(enum action event, enum control control, u32 amount) {
    instant += 32*CLOCK;
    packet = 0;
    if (control == REMOVE) connected = 0;
    if (control == REATTACH) {
        assert(retry_at > instant);
        instant = retry_at;
        connected = 1;
    }
    if (control == STOP_PAD) { sensing = 0; sample(); }
    if (control == START_PAD) attach_pad();
    if (control == RESET) device[3] = 0;
    if (event == M_MOVE || event == M_DOWN || event == M_UP)
        packet = (1U<<31) | (event == M_MOVE ? (amount<<8) : event == M_DOWN);
    input_tick(instant, CLOCK);
    if (pad[0] && (event == T_MOVE || event == T_DOWN || event == T_UP)) {
        if (event == T_MOVE) finger += 2*amount;
        pressed = event == T_DOWN;
        sample();
    }
    sync_inputs();
    if (dirty) cursor(0);
}

/* Single-step the same fixture. Only idle and bounded motions are offered.
 * Always return both witnesses. The lab can withhold a reading afterwards. */
static void feedback(u32 clean) {
    for (int i=0; i<24; i++) {
        int event = getchar();
        if (event == EOF) return;
        int amount = getchar(), change = getchar();
        assert(event >= IDLE && event <= T_MOVE && amount > 0 && amount <= 9);
        assert(change >= 0 && change <= 2);
        if (change == 1) {
            if (event == M_MOVE) device[3] = 0;
            else pad[3] = 0;
        }
        if (change == 2) {
            if (event == M_MOVE) mouse_epoch++;
            else touch_epoch++;
        }
        step_input(event, ORDINARY, (u32)amount);
        printf("{\"link\":");
        controller();
        printf(",\"view\":");
        view(clean);
        puts("}");
        fflush(stdout);
    }
}

int main(int argc, char **argv) {
    static const char *attempt[] = {
        "null", "[\"mouse\",\"move\"]", "[\"touchpad\",\"move\"]",
        "[\"mouse\",\"press\"]", "[\"mouse\",\"release\"]",
        "[\"touchpad\",\"press\"]", "[\"touchpad\",\"release\"]"
    };
    setup();
    u32 clean = fingerprint(23,159,133,44);
    step_input(T_MOVE, ORDINARY, 9);  /* Establish a visible starting tip. */
    if (argc == 2 && !strcmp(argv[1], "--feedback")) {
        feedback(clean);
        return 0;
    }
    assert(argc == 1 && getchar() == EOF);
    for (u32 i = 0; i < sizeof(windows)/sizeof(*windows); i++) {
        step_input(windows[i].event, windows[i].control, 9);
        printf("{\"seq\":%u,\"attempt\":%s,\"link\":", i, attempt[windows[i].event]);
        if (windows[i].control == NO_LINK) printf("null");
        else controller();
        printf(",\"view\":");
        if (windows[i].control == NO_VIEW) printf("null");
        else view(clean);
        puts("}");
    }
}
