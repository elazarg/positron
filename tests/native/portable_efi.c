/* Firmware doubles. No device access or UEFI service is required. */
#include <assert.h>
#include <string.h>
#include "main.c"
#include "media.c"

const struct fingerprint mouse_pin = {0}, pack_pin = {0};

static void empty_host(void) {
    struct services bs = {0};
    struct system s = {.bs = &bs};
    assert(efi_main(&s, &s) == UNSUPPORTED);
    s.header.signature = 0x5453595320494249ULL;
    s.header.size = sizeof(s);
    bs.header.signature = 0x56524553544f4f42ULL;
    bs.header.size = sizeof(bs);
    assert(efi_main(&s, &s) == UNSUPPORTED); /* no usable output */
    assert(!machine.keyboard && !machine.screen.gop);
    assert(desktop.facts.partial && !desktop.facts.count);
    for (unsigned i = 0; i < CARDS; ++i)
        assert(desktop.facts.card[i].state == (i == CPU ? WORKING : UNKNOWN));
}

static u64 dummy_map(u64 *size, void *map, u64 *key, u64 *step, u32 *version) {
    u64 data[] = {7, 0, 0, 512, 0, 0, 2, 0, 0, 256, 0, 0};
    assert(*size >= sizeof(data));
    memcpy(map, data, sizeof(data));
    *key = 0;
    *size = sizeof(data);
    *step = 48;
    *version = 1;
    return 0;
}

static u64 bad_map(u64 *size, void *map, u64 *key, u64 *step, u32 *version) {
    dummy_map(size, map, key, step, version);
    *step = 0;
    return 0;
}

static u64 incomplete(u32 method, const struct guid *id, void *key, u64 *size, void **handles) {
    assert(method == 2 && id && !key && handles);
    *size += 8;
    return 0;
}

static unsigned lines;
static u64 output(struct output *out, const u16 *line) {
    assert(out);
    unsigned n = 0;
    while (line[n] && line[n] != '\r') {
        assert(line[n] >= ' ' && line[n] <= '~');
        ++n;
    }
    assert(n <= 79 && line[n] == '\r' && line[n + 1] == '\n' && !line[n + 2]);
    ++lines;
    return 0;
}

static u64 read_key(struct input *in, struct key *k) {
    assert(in);
    *k = (struct key){.code = '8'};
    return 0;
}

static void console(void) {
    struct output out = {.show = output};
    struct input in = {.read = read_key};
    struct services bs = {.memory = dummy_map, .locate = incomplete};
    struct system s = {.in = &in, .out = &out, .bs = &bs};
    refresh(&s);
    struct inventory *f = &desktop.facts;
    assert(!machine.screen.gop && f->card[DISPLAY].state == WORKING);
    assert(!strcmp(f->card[MEMORY].value, "2 MiB FREE"));
    assert(f->partial && !f->count);
    assert(machine.keyboard && f->card[KEYBOARD].state == REPORTED);
    assert(keyboard(&s, &desktop) == REDRAW && desktop.selected == 8);
    assert(desktop.key_seen && f->card[KEYBOARD].state == WORKING);
    assert(translate((struct key){23, 0}) == 27);
    assert(translate((struct key){8, 0}) == DEL);
    assert(translate((struct key){0, '\r'}) == '\n');
    assert(translate((struct key){0, 0x2603}) == 0);
    bs.memory = bad_map;
    refresh(&s);
    assert(f->card[MEMORY].state == UNKNOWN && !desktop.key_seen);
    for (unsigned i = 0; i < MAX_DEVICES; ++i)
        add_device(f, "Interface");
    for (unsigned v = 0; v <= DRIVERS; ++v) {
        desktop.view = v;
        lines = 0;
        text_view(&out, &desktop);
        assert(lines > 0 && lines < 25);
    }
}

static unsigned blits, fail;
static u64 transfer(struct graphics *g, u32 *buf, u32 op, u64 sx, u64 sy, u64 dx, u64 dy, u64 w,
                    u64 h, u64 delta) {
    assert(buf && !sx && !sy && !delta);
    assert(dx + w <= g->mode->info->width && dy + h <= g->mode->info->height);
    assert((!blits && op == 0) || (blits && op == 2 && h == 1));
    ++blits;
    return fail;
}

static void video(void) {
    enum { W = 641, PITCH = 673, H = 401, SENTINEL = 0x5a5a5a5a };
    static u32 buffer[H * PITCH + 2];
    struct mode_info info = {.width = W, .height = H, .stride = PITCH, .format = 1};
    struct graphics_mode mode = {1, 0, &info, sizeof(info), (u64)(buffer + 1), H * PITCH * 4};
    struct graphics g = {.mode = &mode};
    struct display screen;
    struct cursor mouse = {.x = W - 1, .y = H - 1, .shown = 1};
    struct desktop d = {0};
    struct inventory noisy;
    memset(&noisy, 0xff, sizeof(noisy));
    observe(&d, &noisy);
    for (unsigned fmt = 0; fmt <= 1; ++fmt) {
        memset(buffer, 0x5a, sizeof(buffer));
        info.format = fmt;
        assert(display_mode(&screen, &g) && screen.direct);
        for (unsigned c = 0; c <= CARDS; ++c) {
            action(&d, '0' + c);
            assert(graphics_view(&screen, &d, &mouse, !c));
        }
        action(&d, '\t');
        assert(graphics_view(&screen, &d, &mouse, 0));
        action(&d, 27);
        assert(graphics_view(&screen, &d, &mouse, 0));
        action(&d, 27);
        assert(action(&d, 'D') == INSPECT);
        d.pack = PRESENT;
        assert(graphics_view(&screen, &d, &mouse, 0));
        assert(action(&d, '\n') == REDRAW && d.confirm);
        assert(graphics_view(&screen, &d, &mouse, 0));
        assert(action(&d, 27) == REDRAW);
        assert(buffer[1] == (fmt ? 0x071521 : 0x211507));
        assert(buffer[0] == SENTINEL && buffer[1 + H * PITCH] == SENTINEL);
        for (unsigned i = 0; i < H; ++i)
            for (unsigned j = W; j < PITCH; ++j)
                assert(buffer[1 + i * PITCH + j] == SENTINEL);
    }
    info.width = W - 1;
    assert(!graphics_view(&screen, &d, &mouse, 1));
    info.width = W;
    mode.bytes--;
    assert(!display_mode(&screen, &g));
    mode.bytes++;
    info.stride = W - 1;
    assert(!display_mode(&screen, &g));
    info.stride = PITCH;
    mode.base = ~3ull;
    assert(!display_mode(&screen, &g));
    mode.base = 0;
    mode.bytes = 0;
    g.blt = transfer;
    for (unsigned fmt = 2; fmt <= 3; ++fmt) {
        info.format = fmt;
        assert(display_mode(&screen, &g) && !screen.direct);
        blits = 0;
        assert(graphics_view(&screen, &d, &mouse, 1));
        assert(blits == H + 1);
        assert(graphics_view(&screen, &d, &mouse, 0) && blits == H + 1);
    }
    fail = 1;
    blits = 0;
    assert(!graphics_view(&screen, &d, &mouse, 1));
    info.width = 639;
    assert(!display_mode(&screen, &g));
    info.width = 3840;
    info.height = 2160;
    assert(display_mode(&screen, &g) && screen.scale == 6 && screen.w == 640 && screen.h == 360);
    fail = blits = 0;
    assert(graphics_view(&screen, &d, &mouse, 1) && blits == 2161);
    info.height = 65536;
    assert(!display_mode(&screen, &g));
    mode.info_size = 0;
    assert(!display_mode(&screen, &g));
}

static struct absolute sample_point;
static u64 read_point(struct pointer *device, void *out) {
    (void)device;
    *(struct absolute *)out = sample_point;
    return 0;
}

/* Synthetic firmware events. No USB mouse or captured laptop reports. */
static void firmware_pointer(void) {
    struct extent range = {.end_x = 639, .end_y = 399};
    struct pointer service = {.read = read_point, .range = &range};
    struct machine m = {.screen = {.w = 640, .h = 400, .width = 640, .height = 400, .scale = 1},
                        .absolute = &service};
    struct desktop d = {0};
    struct cursor c = {.x = 320, .y = 200};
    assert(pointer(&m, &d, &c) == UNCHANGED && !c.shown);
    sample_point = (struct absolute){.x = 210, .y = 100, .buttons = 1};
    assert(pointer(&m, &d, &c) == REDRAW && c.shown && c.down);
    assert(d.pointer_seen && d.mouse_driver == ABSENT);
    sample_point = (struct absolute){0};
    assert(pointer(&m, &d, &c) == REDRAW && c.shown && !c.down);
    assert(!c.x && !c.y && !d.selected);
    assert(pointer(&m, &d, &c) == UNCHANGED && c.shown);
    struct services bs = {0};
    struct system sys = {.bs = &bs};
    cursor = c;
    refresh(&sys);
    assert(!cursor.shown);
}

static struct relative delta;
static u64 read_delta(struct pointer *p, void *out) {
    (void)p;
    *(struct relative *)out = delta;
    return 0;
}

static void firmware_motion(void) {
    struct extent units = {.x = 65536, .y = 32768};
    struct pointer service = {.read = read_delta, .range = &units};
    struct machine m = {.screen = {.w = 640, .h = 400}, .relative = &service};
    struct desktop d = {0};
    struct cursor c = {.x = 210, .y = 100};
    delta = (struct relative){.x = 49152, .y = -16384, .left = 1};
    assert(pointer(&m, &d, &c) == REDRAW && c.x == 216 && c.y == 96 && c.down);
    delta = (struct relative){0};
    pointer(&m, &d, &c);
    assert(!c.down && d.selected == 2);
    units.x = 24;
    units.y = 16;
    delta = (struct relative){.x = -1, .y = 1};
    assert(pointer(&m, &d, &c) == UNCHANGED);
    assert(pointer(&m, &d, &c) == REDRAW && c.x == 216 && c.y == 97);
    assert(pointer(&m, &d, &c) == REDRAW && c.x == 215 && c.y == 97);
    c.source = 1;
    assert(pointer(&m, &d, &c) == UNCHANGED && c.y == 97);
    units.y = 12;
    assert(pointer(&m, &d, &c) == UNCHANGED && c.y == 97);
    units.x = 0;
    units.y = ~0ull;
    assert(pointer(&m, &d, &c) == REDRAW && c.x == 214 && c.y == 98);
    service.range = 0;
    assert(pointer(&m, &d, &c) == REDRAW && c.x == 213 && c.y == 99);
    service.range = &units;
    units.x = units.y = 1;
    delta = (struct relative){.x = -2147483647 - 1, .y = 2147483647};
    assert(pointer(&m, &d, &c) == REDRAW && c.x == 0 && c.y == 399);
}

/* Start each photographed press over Processor. The zero-mode control
 * reproduces the raw-count mapping. A clamped position alone always
 * passes a bounds check, so also require the intended selection. */
static void photographed_clicks(void) {
    static const struct relative clicks[][2] = {
        {{.x = -81920, .y = -16384, .left = 1}, {0}},
        {{.x = 49152, .left = 1}, {0}},
        {{.left = 1}, {.x = 32768, .y = -16384}},
        {{.x = 49152, .left = 1}, {0}},
    };
    static const unsigned resolutions[] = {0, 16384, 32768, 65536};
    for (unsigned i = 0; i < 4; ++i) {
        struct extent units = {.x = resolutions[i], .y = resolutions[i]};
        struct pointer service = {.read = read_delta, .range = &units};
        struct machine m = {.screen = {.w = 960, .h = 600}, .relative = &service};
        unsigned hits = 0;
        for (unsigned j = 0; j < 4; ++j) {
            struct cursor c = {.x = 420, .y = 120};
            struct desktop d = {0};
            assert(hit(&d, &m.screen, c.x, c.y) == '2');
            for (unsigned k = 0; k < 2; ++k) {
                delta = clicks[j][k];
                pointer(&m, &d, &c);
            }
            hits += d.selected == 2;
        }
        assert(hits == (resolutions[i] ? 4u : 0u));
    }
}

static void gestures(void) {
    assert(coordinate(50, 10, 90, 641) == 320);
    assert(coordinate(90, 10, 90, 641) == 640);
    assert(coordinate(50, 10, 10, 641) == -1);
    assert(coordinate(0, 0, ~0ull, 641) == -1);
    assert(coordinate(9, 10, 90, 641) == -1);
    assert(limit(0x100000000ll, 641) == 640 && limit(-1, 401) == 0);
    struct display g = {.w = 640, .h = 400};
    struct desktop d = {0};
    struct cursor c = {0};
    assert(hit(&d, &g, 20, 100) == '1' && hit(&d, &g, 210, 100) == '2');
    move(&d, &g, &c, 20, 100, 1, 1);
    move(&d, &g, &c, 20, 100, 0, 2);
    assert(d.pointer_seen && !d.selected);
    move(&d, &g, &c, 20, 100, 1, 2);
    move(&d, &g, &c, 210, 100, 0, 2);
    assert(!d.selected);
    move(&d, &g, &c, 210, 100, 1, 3);
    move(&d, &g, &c, 210, 100, 0, 3);
    assert(d.selected == 2);
    assert(hit(&d, &g, 610, 50) == 27 && hit(&d, &g, 450, 50) == '\t');
    assert(hit(&d, &g, 340, 50) == 'r');
    assert(hit(&d, &g, 240, 50) == 'd');
    assert(action(&d, 'D') == INSPECT);
    assert(!hit(&d, &g, 460, 311));
    d.pack = PRESENT;
    assert(hit(&d, &g, 460, 311) == '\n');
    assert(action(&d, '\n') == REDRAW);
    assert(!hit(&d, &g, 460, 311) && hit(&d, &g, 60, 311) == 'y');
    assert(action(&d, 27) == REDRAW);
    action(&d, '\t');
    assert(hit(&d, &g, 590, 370) == PAGE_DOWN);
    action(&d, 27);
    assert(hit(&d, &g, 340, 50) == 0 && hit(&d, &g, 590, 55) == 27);
}

int main(void) {
    empty_host();
    console();
    video();
    gestures();
    firmware_pointer();
    firmware_motion();
    photographed_clicks();
}
