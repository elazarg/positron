/* Disposable platform. Install two synthetic buses and three children
 * into OVMF's real handle database. Never enumerate physical buses. */
#include "main.c"
#include "../../gate/x86/i2c_pad/route.h"
#include "pad_model.h"

static void *target, *other, *twin, *manager;
static unsigned remaining, group, notifications;
static struct input *keyboard_source;
static struct services *services;
static struct request child = {.operation = MOUSE};

static int ready(u64 *ms) {
    if (group == 5) return -1; /* Loss of the ready source at teardown. */
    if (!remaining) return 0;
    --remaining;
    *ms = 16 * notifications++;
    return 1;
}

static struct pad_route platform = {0, 1, 0x2c, REGISTER, ready};
static const struct guid model = {0x14f3fba4,0x1ed3,0x4838,{2,3,4,5,6,7,8,9}};
static u32 addresses[] = {0x15, 0x2c};
static struct pad_device devices[] = {
    {&model, 3, 1, 1, 1, addresses}, {&model, 4, 1, 1, 1, addresses+1}};
static int broken;
static u64 enumerate(struct pad_catalog *c, const struct pad_device **d) {
    (void)c;
    if (!*d) *d = devices;
    else if (*d == devices) *d = devices+1;
    else if (broken) return 0x800000000000000eULL; /* truncated enumeration */
    else *d = 0;
    return 0;
}

static u64 wrong(const struct pad_io *io, u64 a, void *ev, struct pad_request *r, u64 *s) {
    (void)io; (void)a; (void)ev; (void)r; (void)s;
    mismatch = 1;
    return UNSUPPORTED;
}
static struct pad_endpoint endpoints[] = {
    {{wrong}, &model, 3, 1, 0}, {{0}, &model, 4, 1, 0}, {{wrong}, &model, 4, 1, 0}};

static int owners(void *handle) {
    pad_info_fn info = (pad_info_fn)services->maintenance[0];
    pad_free_fn release = (pad_free_fn)services->pool[1];
    struct pad_open_info *list = 0;
    u64 n = 0;
    if (info(handle, &pad_io_id, &list, &n)) return -1;
    int count = 0;
    for (u64 i = 0; i < n; ++i)
        if (list[i].attributes & 0x30) {
            if (handle == target) manager = list[i].agent;
            ++count;
        }
    return list && release(list) ? -1 : count;
}

static int prepare(void *image, struct services *bs) {
    static struct pad_catalog catalog = {enumerate, 0};
    static void *host[2], *alternate[2], *second;
    void **bus = &platform.controller, *dummy = 0;
    endpoints[1].io = endpoint;
    if (bs->install(&second, &pad_host_id, 0, alternate) ||
        bs->install(&second, &pad_enum_id, 0, &catalog) ||
        bs->install(&twin, &pad_io_id, 0, endpoints+2) ||
        bs->open(second, &pad_host_id, &dummy, image, twin, 8) ||
        bs->install(bus, &pad_host_id, 0, host) ||
        bs->install(bus, &pad_enum_id, 0, &catalog) ||
        bs->install(&other, &pad_io_id, 0, endpoints) ||
        bs->install(&target, &pad_io_id, 0, endpoints+1) ||
        bs->open(*bus, &pad_host_id, &dummy, image, other, 8) ||
        bs->open(*bus, &pad_host_id, &dummy, image, target, 8) ||
        bs->install(&image, &route_id, 0, &platform) ||
        run_driver(bs, image, &child) != PRESENT) return 0;
    struct mouse_api *api = &child.mouse;
    if (!api->bind || !api->report || !api->stop) return 0;
    /* An incomplete or conflicting inventory must never trigger a transfer. */
    platform.ready = 0;
    if (api->bind()) return 0;
    platform.ready = ready;
    platform.configuration++;
    if (api->bind()) return 0;
    platform.configuration--;
    u32 previous = addresses[0];
    addresses[0] = addresses[1];
    if (api->bind()) return 0;
    addresses[0] = previous;
    devices[0].index = 4;
    if (api->bind()) return 0;
    devices[0].index = 3;
    endpoints[1].revision++;
    if (api->bind()) return 0;
    endpoints[1].revision--;
    endpoints[0].index = 4;
    if (api->bind()) return 0;
    endpoints[0].index = 3;
    broken = 1;
    if (api->bind()) return 0;
    broken = 0;
    if (bs->open(target, &pad_io_id, &dummy, image, other, 8) ||
        api->bind() || bs->release(target, &pad_io_id, image, other)) return 0;
    if (bs->open(target, &pad_io_id, &dummy, image, target, 0x10) ||
        api->bind() || owners(target) != 1 || bs->release(target, &pad_io_id, image, target) ||
        owners(target) || step || mismatch) return 0;
    if (!api->bind() || owners(target) != 1 || owners(other) || owners(twin)) return 0;
    if (!manager || manager == image) return 0;
    unsigned before = step;
    struct relative event;
    return before && api->bind() && !api->report(&event) && step == before && !mismatch;
}

static u64 next(struct input *in, struct key *key) {
    (void)in;
    u64 status = keyboard_source->read(keyboard_source, key);
    if (status || group > 4 || key->scan != 15 + group || remaining) return status;
    if (group < 4) {
        remaining = batches[group++];
        return UNSUPPORTED;
    }
    ++group;
    struct relative event;
    unsigned before = step;
    if (child.mouse.report(&event) != -1 || child.mouse.report(&event) ||
        child.mouse.bind() || step != before) return UNSUPPORTED;
    /* Refuse the first restore write. Retry the same transaction. */
    inject_error = step + 1;
    if (child.mouse.stop() || step != inject_error || owners(target) != 1) return UNSUPPORTED;
    --step;
    inject_error = 0;
    /* The firmware must be able to call the resident driver's Stop too. */
    if (services->disconnect(target, manager, 0) || owners(target) || !child.mouse.stop() ||
        owners(other) || owners(twin) || mismatch ||
        step != sizeof(script)/sizeof(script[0]) || notifications != 10) return UNSUPPORTED;
    pointer_driver.mouse.report = 0;
    *key = (struct key){.code = 'r'};
    return 0;
}

static int passive(void) { return 0; }
u64 fixture_main(void *image, struct system *s) {
    services = s->bs;
    if (!prepare(image, services)) return UNSUPPORTED;
    keyboard_source = s->in;
    struct input input = {.read = next};
    struct system local;
    __builtin_memcpy_inline(&local, s, sizeof(local));
    local.in = &input;
    /* The stock bind UI labels all active children as USB mice. The test
     * has already bound the child, so retain the firmware inventory label. */
    pointer_driver.mouse = (struct mouse_api){passive, 0, child.mouse.report, child.mouse.stop};
    return efi_main(image, &local);
}
