/* QEMU fixture only. Feed a single absolute sample per function key to the
 * portable input loop. The original firmware tables remain untouched. */
#include "main.c"

static struct input *keyboard_input;
static unsigned pending;
static struct extent range;

static u64 sample_pad(struct pointer *device, void *out) {
    (void)device;
    if (!pending) return UNSUPPORTED;
    const struct display *g = &machine.screen;
    range.end_x = g->width - 1;
    range.end_y = g->height - 1;
    struct absolute *a = out;
    a->x = pending == 17 ? 0 : g->left + 310 * g->scale;
    a->y = pending == 17 ? 0 : g->top + 110 * g->scale;
    a->z = 0;
    a->buttons = pending == 15;
    pending = 0;
    return 0;
}

static u64 next_key(struct input *in, struct key *key) {
    (void)in;
    static struct pointer pad = {.read = sample_pad, .range = &range};
    u64 status = keyboard_input->read(keyboard_input, key);
    if (status || key->scan < 15 || key->scan > 17) return status;
    /* F5 contact on Processor, F6 release there, F7 release at zero. */
    machine.absolute = &pad;
    pending = key->scan;
    return UNSUPPORTED;
}

u64 fixture_main(void *image, struct system *system) {
    if (!system || !system->in || !system->in->read) return UNSUPPORTED;
    keyboard_input = system->in;
    struct input input = {.read = next_key};
    struct system local;
    __builtin_memcpy_inline(&local, system, sizeof(local));
    local.in = &input;
    return efi_main(image, &local);
}
