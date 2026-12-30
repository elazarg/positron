/* Scratchpad only. The pinned pointer driver can request a local count.
 * Storage and power actions require the keyboard. */
#include "journal.h"
#include "driver.h"
#include "finish.h"

#define STORE_NAME "Trial USB"
#define SELECT_HINT "F2  Select trial USB"
static const char *end_hint(void) { return power_available() ? "F10  End session" : 0; }
static struct cursor pointer;
static void cancel_press(void) { pointer.pressed = 0; }
static void paint_pointer(void);
#include "editor.h"

static void paint_pointer(void) {
    const struct cursor *c = &pointer;
    if (!c->shown) return;
    rect(16, H - 8, 90, 1, CYAN);
    for (int i = 0; i < 13; ++i)
        for (int j = 0; j <= i / 2; ++j)
            rect(c->x + j, c->y + i, 1, 1,
                 !j || j == i / 2 || i == 12 ? BG : c->down ? GREEN : WHITE);
}

static struct request mouse = {.operation = MOUSE};
static int clamp(int n, int limit) { return n < 0 ? 0 : n > limit ? limit : n; }

static int motion(void) {
    struct relative r;
    int status = mouse.mouse.report(&r);
    if (!status) return 0;
    struct cursor *c = &pointer;
    if (status != 1 || in_menu(ending)) {
        c->down = c->shown = c->pressed = 0;
        return 1;
    }
    c->x = clamp(c->x + r.x, W - 7);
    c->y = clamp(c->y + r.y, H - 13);
    c->shown = 1;
    int count = shown && c->x >= 16 && c->x < 106 && c->y >= (int)H - 22 && c->y < (int)H - 6;
    if (r.left && !c->down) c->pressed = count;
    if (!r.left && c->down && c->pressed && count) worker = worker_step(&desk.draft, 16, 0);
    c->down = r.left;
    return 1;
}

u64 media_main(void *image, struct system *sys) {
    if (init_screen(image, sys)) return UNSUPPORTED;
    struct services *bs = sys->bs;
    runtime = sys->runtime;
    if (direct_usb && bs->event && bs->check && bs->set_timer &&
        bs->event(0x80000000, 0, 0, 0, &deadline))
        deadline = 0;
    start_store(image, bs);
    void *events[] = {sys->in->wait, 0};
    unsigned count = 1;
    if (bs->event && bs->set_timer && run_driver(bs, image, &mouse) == PRESENT &&
        mouse.mouse.stop && mouse.mouse.bind && mouse.mouse.report) {
        stop_pointer = mouse.mouse.stop;
        if (mouse.mouse.bind() == 1 && !bs->event(0x80000000, 0, 0, 0, &events[1]) &&
            events[1] && !bs->set_timer(events[1], 1, 160000))
            count = 2;
    }
    worker = worker_step(&desk.draft, 0, 1);
    paint(1, 0);
    for (;;) {
        u64 index;
        struct key k;
        if (bs->wait(count, events, &index) && bs->stall) bs->stall(16000);
        if (!sys->in->read(sys->in, &k)) {
            keypress(k);
            paint(0, 0);
        } else if (count == 2 && motion())
            paint(0, 0);
    }
}
