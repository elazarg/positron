/* Guest fixture only. F5 and the button gestures use photographed deltas.
 * F6 and F9 are synthetic positioning moves. The resolution is a hypothesis. */
#include "main.c"

static struct input *keys;
static unsigned pending;
static struct extent units = {.x = 65536, .y = 65536};

static u64 read_motion(struct pointer *p, void *out) {
    (void)p;
    static const struct relative samples[] = {
        {376832, 32768, 0, 0, 0},
        {-216 * 8192, -194 * 8192, 0, 0, 0},
        {49152, 0, 0, 1, 0},
        {0, 0, 0, 0, 0},
        {-225 * 8192, 0, 0, 0, 0},
        {-81920, -16384, 0, 1, 0},
    };
    if (!pending) return UNSUPPORTED;
    *(struct relative *)out = samples[pending - 15];
    pending = 0;
    return 0;
}

static u64 next_key(struct input *in, struct key *key) {
    (void)in;
    static struct pointer pad = {.read = read_motion, .range = &units};
    u64 status = keys->read(keys, key);
    if (status || key->scan < 15 || key->scan > 20) return status;
    machine.relative = &pad;
    pending = key->scan;
    return UNSUPPORTED;
}

u64 fixture_main(void *image, struct system *system) {
    keys = system->in;
    struct input input = {.read = next_key};
    struct system local;
    __builtin_memcpy_inline(&local, system, sizeof(local));
    local.in = &input;
    return efi_main(image, &local);
}
