/* Exercise the real key dispatcher and GOP presenter with synthetic services. */
#include <assert.h>
#include <string.h>
#define PORTABLE_VERSION "USB VM / DIRECT"
#include "../../bench/keep_media/session.c"

const unsigned direct_usb = 1;
void (*input_turn)(int);
static unsigned dispatches, rows, full, waits, timers, consumed, available, fills;
static int late, fail_timer, fail_blt;
static struct key pending[40];

void bind_fixture(void *image, struct services *bs) {
    (void)image;
    (void)bs;
}
unsigned run_driver(struct services *bs, void *image, struct request *request) {
    (void)bs;
    (void)image;
    (void)request;
    return ABSENT;
}
int transport_ready(void) { return 1; }
int can_reconnect(const struct workspace *w) {
    (void)w;
    return 0;
}
int finish_usb(void) {
    assert(0);
    return 0;
}
int can_finish(const struct workspace *w) {
    (void)w;
    return 0;
}
int check_store(const struct workspace *w, const struct note *n) {
    (void)w;
    (void)n;
    assert(0);
    return 0;
}
void open_store(struct workspace *w, struct note *n) {
    (void)w;
    (void)n;
}

void media_key(struct workspace *w, const struct note *n, unsigned scan) {
    assert(w == &book && n == &desk.draft && scan == 14 && input_turn);
    ++dispatches;
    input_turn(1);
    input_turn(0);
}

static u64 timer(void *event, u32 mode, u64 delay) {
    assert(event == deadline && mode == 2 && (delay == 500000 || delay == 1500000));
    ++timers;
    return fail_timer;
}
static u64 check_timer(void *event) {
    assert(event == deadline);
    return !late;
}
static u64 wait_key(u64 count, void **events, u64 *which) {
    assert(count == 2 && events[0] == deadline && events[1] == host->in->wait);
    ++waits;
    *which = consumed < available;
    return 0;
}
static u64 read_key(struct input *in, struct key *k) {
    assert(in == host->in);
    if (consumed == available)
        return 1;
    *k = pending[consumed++];
    return 0;
}
static u64 blt(struct graphics *g, u32 *pixels, u32 op, u64 sx, u64 sy, u64 x, u64 y, u64 width,
               u64 height, u64 step) {
    assert(g == output && !sx && !sy && !step);
    if (!op) {
        assert(!x && !y && *pixels == BG && width == screen_width && height == screen_height);
        ++fills;
        return fail_blt;
    }
    assert(op == 2 && height == scale && width && width % scale == 0);
    assert(x + width <= screen_width && y + height <= screen_height);
    if (width == scale * W) assert(x == (screen_width - width) / 2);
    for (u64 j = 1; j < height; ++j)
        assert(!memcmp(pixels, pixels + j * width, width * sizeof(*pixels)));
    for (u64 i = 0; i < width; ++i)
        assert(pixels[i] == pixels[i - i % scale]);
    ++rows;
    full += width == scale * W;
    return fail_blt;
}

int main(void) {
    struct mode_info info = {.width = 1280, .height = 800};
    struct graphics_mode mode = {.count = 1, .info = &info, .info_size = sizeof(info)};
    struct graphics g = {.mode = &mode, .blt = blt};
    struct services bs = {.set_timer = timer, .wait = wait_key, .check = check_timer};
    struct input keyboard = {.read = read_key, .wait = &keyboard};
    struct system system = {.bs = &bs, .in = &keyboard};
    output = &g;
    host = &system;
    deadline = &bs;
    worker = worker_step(&desk.draft, 0, 1);
    assert(ready_screen());
    --info.width;
    paint(1, 0);
    assert(!shown && !rows);
    ++info.width;
    --mode.info_size;
    assert(!ready_screen());
    ++mode.info_size;
    paint(0, 0);
    assert(shown && rows == H && full == H);
    rows = full = 0;
    paint(0, 0);
    assert(shown && !rows);

    struct key save = {.scan = 14};
    mode.count = 2;
    ++mode.current;
    keypress(save);
    assert(!shown && !dispatches && !rows);
    --mode.current;
    paint(0, 0);
    assert(shown && full == H);
    rows = full = 0;
    fail_blt = 1;
    keypress(save);
    assert(!shown && rows == 1 && !dispatches);
    fail_blt = 0;
    keypress(save);
    assert(!dispatches);
    paint(0, 0);
    assert(shown && full == H);

    /* Only editing and a local count may run inside a save. */
    struct key mixed[] = {{14, 0},  {20, 0},  {12, 0}, {13, 0}, {15, 0},
                          {0, 'a'}, {0, 'b'}, {4, 0},  {16, 0}};
    available = sizeof(mixed) / sizeof(*mixed);
    memcpy(pending, mixed, sizeof(mixed));
    late = pointer.pressed = 1;
    keypress(save);
    assert(!input_turn && !pointer.pressed && dispatches == 1 && ending == EDITING);
    assert(consumed == available && timers == 2 && waits == available + 1);
    assert(book.dirty && desk.draft.cursor == 1 && same_revision(&desk.draft, "ab", 2));
    assert(strstr(worker, "2 characters / 1 line") && shown);

    for (unsigned i = 0; i < 40; ++i)
        pending[i] = (struct key){.code = 'z'};
    available = 40;
    consumed = waits = late = 0;
    keypress(save);
    assert(dispatches == 2 && !waits && consumed == 32 && timers == 3);
    assert(desk.draft.size == 34 && strstr(worker, "Draft changed"));
    fail_timer = 1;
    keypress(save);
    assert(dispatches == 3 && !waits && consumed == 40 && timers == 4 && !deadline);
    keypress(save);
    assert(dispatches == 4 && !waits && timers == 4 && !input_turn);

    /* Last legal cursor and pointer positions. */
    memset(desk.draft.text, '~', MAX_TEXT);
    desk.draft.size = desk.draft.cursor = MAX_TEXT;
    book.request.snapshot = desk.draft;
    book.sequence = ~0U;
    pointer = (struct cursor){.shown = 1, .x = W - 7, .y = H - 13};
    paint(0, 0);
    assert(shown);

    static const unsigned modes[][5] = {
        {640, 360, 1, 640, 360}, {1025, 769, 1, 960, 600}, {1280, 720, 2, 640, 360},
        {1920, 1080, 3, 640, 360}, {1920, 1200, 3, 640, 400}, {3840, 2160, 6, 640, 360},
        {16384, 16384, 6, 960, 600}};
    scale = 0;
    info.width = 639;
    assert(!ready_screen());
    info.width = 640;
    info.height = 359;
    assert(!ready_screen());
    info.height = 16385;
    assert(!ready_screen());
    for (unsigned i = 0; i < sizeof(modes) / sizeof(modes[0]); ++i) {
        const unsigned *m = modes[i];
        scale = rows = full = fills = 0;
        info.width = m[0];
        info.height = m[1];
        assert(ready_screen() && scale == m[2] && W == m[3] && H == m[4]);
        pointer.x = W - 7;
        pointer.y = H - 13;
        paint(1, 0);
        assert(shown && full == H && rows == H);
        assert(fills == (W * scale != m[0] || H * scale != m[1]));
        paint(0, 0);
        assert(rows == H);
    }
}
