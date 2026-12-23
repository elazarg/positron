/* Guest only. Supply Simple Pointer on a private copy of the services table.
 * One stroke in mm, different encodings. No display geometry or target here. */
#include "main.c"

static struct system *host;
static struct extent mode;
static int remaining, dx, dy, button;

static u64 read_stroke(struct pointer *p, void *out) {
    (void)p;
    if (!remaining) return 0x8000000000000006ULL; /* EFI_NOT_READY */
    int x = dx / remaining, y = dy / remaining;
    dx -= x;
    dy -= y;
    --remaining;
    *(struct relative *)out = (struct relative){x, y, 0, button, 0};
    return 0;
}

static u64 locate(const struct guid *id, void *registration, void **out) {
    static const struct guid simple = {
        0x31878c87, 0x0b75, 0x11d5, {0x9a, 0x4f, 0, 0x90, 0x27, 0x3f, 0xc1, 0x4d}};
    static struct pointer service = {.read = read_stroke, .range = &mode};
    for (unsigned i = 0; i < sizeof(simple); ++i)
        if (((const u8 *)id)[i] != ((const u8 *)&simple)[i])
            return host->bs->protocol(id, registration, out);
    *out = &service;
    return 0;
}

static u64 next_key(struct input *in, struct key *key) {
    (void)in;
    static const struct encoding { int x, y, reports; } encodings[] = {
        {4, 4, 1}, {37, 53, 17}, {1000, 250, 31}, {100000, 99991, 41},
        {37, 53, 17}, {1000, 250, 31}
    };
    u64 status = host->in->read(host->in, key);
    if (status || key->scan < 13 || key->scan > 22) return status;
    unsigned f = key->scan - 10;
    remaining = 1;
    button = f == 11;
    dx = dy = 0;
    if (f == 3 || f == 4) {
        mode.x = mode.y = 10;
        dx = dy = f == 4 ? 1500 : -100;
    } else if (f <= 10) {
        const struct encoding *e = encodings + f - 5;
        dx = -13 * e->x;
        dy = -21 * e->y;
        remaining = e->reports;
        mode.x = f == 9 ? 0 : e->x;
        mode.y = f == 9 ? 0 : f == 10 ? e->y / 2 : e->y;
    }
    return UNSUPPORTED;
}

u64 fixture_main(void *image, struct system *system) {
    host = system;
    struct input input = {.read = next_key};
    struct system local;
    struct services services;
    __builtin_memcpy_inline(&local, system, sizeof(local));
    __builtin_memcpy_inline(&services, system->bs, sizeof(services));
    services.protocol = locate;
    local.bs = &services;
    local.in = &input;
    return efi_main(image, &local);
}
