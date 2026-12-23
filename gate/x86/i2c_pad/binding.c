/* Bind only a platform-supplied route. Never guess a register, claim a
 * different bus with the same address or disconnect an existing driver. */
#include "route.h"

static struct services *bs;
static struct pad_route *route;
static struct pad_state state;
static void *attached;
static int tap_up, cancelled;
static struct binding driver;

static int equal(const struct guid *a, const struct guid *b) {
    if (a->a != b->a || a->b != b->b || a->c != b->c) return 0;
    for (unsigned i = 0; i < 8; ++i) if (a->d[i] != b->d[i]) return 0;
    return 1;
}

/* Reject duplicate identities even at different addresses. An endpoint
 * exposes its identity, but the bus catalog alone knows the address. */
static const struct pad_device *lookup(void) {
    if (!route->controller || !route->ready || route->address < 8 ||
        route->address > 0x77 || route->descriptor > 65535) return 0;
    struct pad_catalog *c = interface(bs, route->controller, &pad_enum_id);
    if (!c || !c->next) return 0;
    const struct pad_device *seen[64], *d = 0, *found = 0;
    for (unsigned i = 0; i <= 64; ++i) {
        u64 status = c->next(c, &d);
        if (!status && !d) return found;
        if (status || i == 64 || !d->id || !d->addresses || !d->count || d->count > 32) return 0;
        for (unsigned j = 0; j < i; ++j)
            if (d->index == seen[j]->index && equal(d->id, seen[j]->id)) return 0;
        seen[i] = d;
        if (d->configuration != route->configuration) continue;
        for (unsigned j = 0; j < d->count; ++j)
            if (d->addresses[j] == route->address) {
                if (found || d->count != 1) return 0;
                found = d;
            }
    }
    return 0;
}

static void *resolve(struct pad_endpoint **result) {
    const struct pad_device *d = lookup();
    if (!d) return 0;
    pad_info_fn info = (pad_info_fn)bs->maintenance[0];
    pad_free_fn release = (pad_free_fn)bs->pool[1];
    struct pad_open_info *list = 0;
    u64 n = 0;
    if (info(route->controller, &pad_host_id, &list, &n) || !list) return 0;
    void *found = 0;
    for (u64 i = 0; n <= 128 && i < n; ++i) {
        if (!(list[i].attributes & 8)) continue; /* BY_CHILD_CONTROLLER */
        void *child = list[i].controller;
        struct pad_endpoint *e = child ? interface(bs, child, &pad_io_id) : 0;
        if (!e || !e->id) { found = 0; break; }
        if (e->index != d->index || !equal(e->id, d->id)) continue;
        if (found || e->revision != d->revision || !e->io.queue) { found = 0; break; }
        found = child;
        *result = e;
    }
    return release(list) ? 0 : found;
}

/* A prior BY_DRIVER claim is also checked atomically by OpenProtocol.
 * Refuse child relationships even when there is no managing driver. */
static int available(void *child) {
    pad_info_fn info = (pad_info_fn)bs->maintenance[0];
    pad_free_fn release = (pad_free_fn)bs->pool[1];
    struct pad_open_info *list = 0;
    u64 n = 0;
    if (info(child, &pad_io_id, &list, &n)) return 0;
    int ok = n <= 128 && (!n || list);
    for (u64 i = 0; ok && i < n; ++i)
        if (list[i].attributes & (8 | 0x10 | 0x20)) ok = 0;
    return (!list || !release(list)) && ok;
}

static u64 stop(struct binding *self, void *child, u64 count, void **children) {
    (void)children;
    if (self != &driver || !child || child != attached || count) return UNSUPPORTED;
    cancelled = 1;
    tap_up = 0;
    if (!pad_close(&state)) return 0x8000000000000007ULL;
    u64 status = bs->release(child, &pad_io_id, self->handle, child);
    if (!status) attached = 0;
    return status;
}

static void *requested;
static u64 supports(struct binding *self, void *child, void *path) {
    return self == &driver && requested && child == requested && !path && !attached ? 0 : UNSUPPORTED;
}

static u64 start(struct binding *self, void *child, void *path) {
    if (supports(self, child, path) || !available(child)) return UNSUPPORTED;
    void *claimed = 0;
    /* BY_DRIVER fails if another driver already manages this interface. */
    u64 status = bs->open(child, &pad_io_id, &claimed, self->handle, child, 0x10);
    if (status) return status;
    attached = child;
    struct pad_endpoint *endpoint = 0;
    if (resolve(&endpoint) == child && claimed == endpoint &&
        pad_open(&state, &endpoint->io, route->descriptor)) {
        cancelled = 0;
        return 0;
    }
    /* A failed restore keeps the binding available for a later Stop. */
    if (stop(self, child, 0, 0)) return 0;
    return UNSUPPORTED;
}

static struct binding driver = {supports, start, stop, 0x10, 0, 0};

static int bind(void) {
    if (attached) return state.ready;
    struct pad_endpoint *endpoint = 0;
    requested = resolve(&endpoint);
    if (requested) start(&driver, requested, 0);
    requested = 0;
    return state.ready;
}

static int finish(void) {
    return !attached || !stop(&driver, attached, 0, 0);
}

static int sample(struct relative *out) {
    *out = (struct relative){0};
    if (cancelled) { cancelled = 0; return -1; }
    if (!state.ready) return 0;
    if (tap_up) { tap_up = 0; return 1; }
    u64 ms = 0;
    int ready = route->ready(&ms);
    if (ready < 0) { state.ready = 0; return -1; }
    if (!ready) return 0;
    struct pad_event e;
    int status = pad_read(&state, ms, &e);
    if (status != PAD_EVENT) return status;
    *out = (struct relative){e.dx, e.dy, 0, e.down || e.tap, 0};
    tap_up = e.tap;
    return 1;
}

u64 pad_main(void *image, struct system *s) {
    static const struct guid binding_id = {
        0x18a031ab,0xb443,0x4d1a,{0xa5,0xc0,12,9,0x26,0x1e,0x9f,0x71}};
    struct request *r = request(image, s);
    if (!r || r->operation != MOUSE || bs) return UNSUPPORTED;
    struct loaded *app = interface(s->bs, image, &loaded_id);
    route = app ? interface(s->bs, app->parent, &route_id) : 0;
    if (!route || !s->bs->open || !s->bs->release || !s->bs->maintenance[0] ||
        !s->bs->pool[1] || !s->bs->install) return UNSUPPORTED;
    driver.image = driver.handle = image;
    if (s->bs->install(&driver.handle, &binding_id, 0, &driver)) return UNSUPPORTED;
    bs = s->bs;
    r->mouse = (struct mouse_api){bind, 0, sample, finish};
    r->result = PRESENT;
    return 0;
}
