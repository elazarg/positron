/* Real map loop, hit testing and presenter. Firmware and input are doubles. */
#include <assert.h>
#include <string.h>
#include "platform.h"
static int present_frame(const struct display *, const struct desktop *, const struct cursor *,
                         int);
#define graphics_view present_frame
#include "../../bench/dev_cycle/host.c"
#undef graphics_view

const u8 module[] = {0};
const u32 module_bytes = sizeof(module);
static struct companion peer;
static struct relative events[256];
static unsigned length, consumed, polls, stop_at, fail_at, lost;
static int down, up, keyboard;
enum { STRIDE = 1936, HEIGHT = 1080 };
static u32 pixels[STRIDE * HEIGHT], reference[STRIDE * HEIGHT];
static struct mode_info info = {.width = 1920, .height = HEIGHT, .format = 1, .stride = STRIDE};
static struct graphics_mode mode = {
    .count = 1, .info = &info, .info_size = sizeof(info), .bytes = sizeof(pixels)};
static struct graphics gop = {.mode = &mode};

void discover(struct system *s, struct machine *m, struct inventory *i) {
    (void)s;
    (void)i;
    mode.base = (u64)pixels;
    assert(display_mode(&m->screen, &gop));
}

static int present_frame(const struct display *g, const struct desktop *d, const struct cursor *c,
                         int fresh) {
    assert(peer.on_map && fresh == !peer.map_frames);
    if (fail_at == peer.map_frames + 1)
        return 0;
    assert(graphics_view(g, d, c, fresh));
    mode.base = (u64)reference;
    assert(graphics_view(g, d, c, 1));
    mode.base = (u64)pixels;
    assert(!memcmp(pixels, reference, sizeof(pixels)));
    if (c->down)
        down = 1;
    if (down && !c->down)
        up = 1;
    return 1;
}

static void pump(void) {
    assert(peer.map_frames && peer.on_map);
    if (++polls == stop_at)
        peer.development = 2;
}

static int next_report(struct relative *p) {
    if (consumed == length)
        return lost ? -1 : 0;
    *p = events[consumed++];
    return 1;
}

static u64 read_key(struct input *in, struct key *k) {
    (void)in;
    if (!keyboard && (consumed < length || lost))
        return 1;
    *k = (struct key){.code = keyboard ? keyboard : 'r'};
    keyboard = 0;
    return 0;
}

static struct input keys = {.read = read_key};
static struct services bs;
static struct system host = {.in = &keys, .bs = &bs};
static struct loaded app = {.parent = &peer, .device = &keys};
static int timer_error, timers, loads;

void *interface(struct services *services, void *handle, const struct guid *id) {
    assert(services == &bs);
    if (handle == &host && id == &loaded_id)
        return &app;
    if (handle == app.parent && id == &companion_id)
        return &peer;
    return handle == app.device ? (void *)module : 0;
}

static u64 timer(u64 timeout, u64 code, u64 n, u16 *data) {
    assert(!timeout && code == 0x10000 && !n && !data);
    ++timers;
    return timer_error;
}
static u64 load(u8 boot, void *parent, const u8 *path, void *data, u64 n, void **handle) {
    assert(!boot && parent == &host && path == module && data == module && n == module_bytes);
    assert(handle && !*handle && timers && !timer_error);
    ++loads;
    return UNSUPPORTED;
}
static u64 start(void *image, u64 *n, u16 **data) {
    (void)image;
    (void)n;
    (void)data;
    assert(0);
}
static u64 unload(void *image) {
    (void)image;
    assert(0);
}
static u64 stall(u64 delay) {
    assert(delay == 3000 && polls < 12);
    return 0;
}

static void setup(void) {
    peer.development = 1;
    peer.pump = pump;
    task.mouse.report = next_report;
    length = consumed = polls = stop_at = fail_at = lost = 0;
    keyboard = down = up = 0;
    memset(events, 0, sizeof(events));
}

int main(void) {
    bs = (struct services){.load = load, .start = start, .unload = unload, .stall = stall};
    setup();
    assert(efi_main(&host, &host) == UNSUPPORTED && !loads);
    bs.watchdog = timer;
    timer_error = 1;
    assert(efi_main(&host, &host) == UNSUPPORTED && timers == 1 && !loads);
    timer_error = 0;
    assert(efi_main(&host, &host) == UNSUPPORTED && timers == 2 && loads == 1);

    /* A saturated source must yield to the observer after 64 reports.
     * Clipping at the left edge before moving right lands on Processor. */
    length = 130;
    events[0] = (struct relative){.x = -400, .y = -90};
    events[1].x = 220;
    events[128].left = 1;
    map(&host, &peer);
    assert(!peer.on_map && peer.map_exit == REFRESHED && peer.max_batch == 64);
    assert(peer.map_reports == length && polls == 5 && peer.map_frames == polls);
    assert(down && up && peer.last_card == 2 && desktop.selected == 2);

    setup();
    keyboard = '1';
    map(&host, &peer);
    assert(!peer.map_reports && !peer.last_card && desktop.selected == 1);
    assert(peer.map_exit == REFRESHED && peer.map_frames == 2);

    setup();
    length = 2;
    events[0] = (struct relative){.x = -100, .y = -90, .left = 1};
    events[1].x = -160; /* Release on a different card. */
    map(&host, &peer);
    assert(down && up && !peer.last_card);
    events[1].x = 0;
    consumed = polls = 0;
    fail_at = 3;
    map(&host, &peer);
    assert(!peer.last_card && peer.map_exit == DISPLAY_FAILED && peer.map_frames == 2);

    setup();
    lost = 1;
    map(&host, &peer);
    assert(peer.map_exit == INPUT_LOST && !peer.last_card);
    setup();
    length = 200;
    stop_at = 2;
    map(&host, &peer);
    assert(peer.map_exit == FINISHED && !peer.on_map && consumed == 64 && polls == 2);
    return 0;
}
