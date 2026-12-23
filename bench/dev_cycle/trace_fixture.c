/* Test only. Supply invented reports to the normal map and trace view. */
#include "input_view.h"

static struct input *real;
static unsigned pending, gesture;
static struct extent bounds = {.end_x = 2000, .end_y = 2000};

static u64 absolute_read(struct pointer *p, void *data) {
    (void)p;
    if (!pending || gesture == 20) return UNSUPPORTED;
    unsigned down = --pending;
    unsigned x = gesture & 1 ? 0 : 1000, y = gesture < 17 ? 0 : 1000;
    if (gesture == 19) x = y = 0;
    if (gesture == 21) {
        x = down ? 1345 : 0;
        y = down ? 1678 : 0;
    }
    *(struct absolute *)data = (struct absolute){x, y, 0, down};
    return 0;
}

static u64 relative_read(struct pointer *p, void *data) {
    (void)p;
    if (!pending || gesture != 20) return UNSUPPORTED;
    pending = 0;
    *(struct relative *)data = (struct relative){-17, 23, 0, 0, 0};
    return 0;
}

static u64 inject(struct input *in, struct key *key) {
    (void)in;
    static struct pointer pad = {.read = absolute_read, .range = &bounds};
    static struct pointer mouse = {.read = relative_read};
    machine.absolute = &pad;
    machine.relative = &mouse;
    u64 status = real->read(real, key);
    if (status || key->scan < 15 || key->scan > 21) return status;
    gesture = key->scan;
    pending = gesture == 19 ? 1 : 2;
    return UNSUPPORTED;
}

u64 fixture_main(void *image, struct system *sys) {
    real = sys->in;
    struct input fake = {.read = inject};
    struct system local;
    __builtin_memcpy_inline(&local, sys, sizeof(local));
    local.in = &fake;
    return workspace(image, &local);
}
