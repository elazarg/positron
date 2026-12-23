/* QEMU fixture. Trigger a batch of simulated interrupts with F5..F9.
 * The map consumes the driver's deltas through its resident pointer API. */
#include "main.c"
#include "pad_model.h"

static struct input *keyboard_source;
static unsigned remaining, release_tap, group;
static int deliver(struct relative *r) {
    if (release_tap) {
        release_tap = 0;
        *r = (struct relative){0};
        return 1;
    }
    while (remaining) {
        --remaining;
        struct pad_event e;
        int status = pad_read(&pad, 16 * step, &e);
        if (status < 0) return -1;
        if (status == PAD_EVENT) {
            *r = (struct relative){e.dx, e.dy, 0, e.down || e.tap, 0};
            release_tap = e.tap;
            return 1;
        }
    }
    return 0;
}

static u64 next(struct input *in, struct key *k) {
    (void)in;
    u64 status = keyboard_source->read(keyboard_source, k);
    if (status || k->scan != 15 + group || remaining || group > 4) return status;
    if (group == 4) {
        ++group;
        if (!pad_close(&pad) || mismatch || step != sizeof(script)/sizeof(script[0]))
            return UNSUPPORTED;
        *k = (struct key){.code = 'r'};
        pointer_driver.mouse.report = 0;
        return 0;
    }
    pointer_driver.mouse.report = deliver;
    remaining = batches[group++];
    return UNSUPPORTED;
}

u64 fixture_main(void *image, struct system *sys) {
    if (!pad_open(&pad, &endpoint, REGISTER)) return UNSUPPORTED;
    keyboard_source = sys->in;
    struct input input = {.read = next};
    struct system local;
    __builtin_memcpy_inline(&local, sys, sizeof(local));
    local.in = &input;
    return efi_main(image, &local);
}
