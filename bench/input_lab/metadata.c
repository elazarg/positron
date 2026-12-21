/* Read firmware records only. The I2C transfer method is deliberately
 * opaque. Even a unique address match says nothing about the device class. */
#include "input.h"

const struct guid i2c_id = {
    0xb60a3e6b, 0x18c4, 0x46e5, {0xa2, 0x9a, 0xc9, 0xa1, 0x06, 0x65, 0xa2, 0x8e}};
static const struct guid enumerate_id = {
    0xda8cd7c4, 0x1c00, 0x49e2, {0x80, 0x3e, 0x52, 0x14, 0xe7, 0x01, 0x89, 0x4c}};

static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};

/* Report just the last PCI node. A route hint does not identify a bus
 * on its own. Skip opaque vendor nodes and device-specific data. */
static u32 last_pci(struct services *bs, void *dev) {
    const u8 *path = interface(bs, dev, &path_id);
    u32 result = 0;
    for (unsigned i = 0; path && i <= 1020;) {
        const u8 *node = path + i;
        unsigned length = node[2] + 256 * node[3];
        if (length < 4 || length > 1024 - i) return 0;
        if (node[0] == 127) return node[1] == 255 && length == 4 ? result : 0;
        if (node[0] == 1 && node[1] == 1 && length == 6 && node[4] < 8 && node[5] < 32)
            result = 0x10000u | node[5] << 8 | node[4];
        i += length;
    }
    return 0;
}

struct opened {
    void *agent, *controller;
    u32 attributes, count;
};
typedef u64 (*info_fn)(void *, const struct guid *, struct opened **, u64 *);
typedef u64 (*free_fn)(void *);
OFFSET(services, maintenance, 296);
OFFSET(services, pool, 64);

const char *owner(struct services *bs, void *dev, const struct guid *type) {
    info_fn info = (info_fn)bs->maintenance[0];
    free_fn release = (free_fn)bs->pool[1];
    struct opened *entries = 0;
    u64 n = 0;
    if (!info || !release || info(dev, type, &entries, &n) || (n && !entries)) return "UNKNOWN";
    const char *answer = n > 256 ? "UNKNOWN" : "UNCLAIMED";
    for (u64 i = 0; i < n && i < 256; ++i) {
        if (entries[i].attributes & 0x20) {
            answer = "EXCLUSIVE";
            break;
        }
        if (entries[i].attributes & 0x10) answer = "BOUND";
    }
    if (entries) release(entries);
    return answer;
}

struct endpoint {
    void *queue;
    const struct guid *id;
    u32 index, revision;
    const void *limits;
};
struct item {
    const struct guid *id;
    u32 index, revision, configuration, count;
    const u32 *addresses;
};
struct catalog {
    u64 (*next)(struct catalog *, const struct item **);
};
OFFSET(endpoint, id, 8);
OFFSET(endpoint, index, 16);
OFFSET(item, addresses, 24);

static int same(const struct guid *a, const struct guid *b) {
    if (a->a != b->a || a->b != b->b || a->c != b->c) return 0;
    for (unsigned i = 0; i < 8; ++i)
        if (a->d[i] != b->d[i]) return 0;
    return 1;
}

static void match(struct survey *s, const struct item *item, unsigned bus) {
    for (unsigned i = 0; i < s->shown; ++i) {
        struct route *r = s->route + i;
        if (!r->available || item->index != r->index || item->revision != r->revision ||
            !same(&r->id, item->id))
            continue;
        ++r->matches;
        r->bus = bus;
        r->configuration = item->configuration;
        r->addresses = item->count;
        if (item->count == 1 && item->addresses)
            r->address = item->addresses[0];
        else
            r->addresses = 0;
    }
}

void describe_i2c(struct services *bs, struct survey *s) {
    void *io[64], *bus[32];
    s->partial = 0;
    s->i2c = handles(bs, &i2c_id, io, 64, &s->partial);
    s->shown = s->i2c < ROUTES ? s->i2c : ROUTES;
    for (unsigned i = 0; i < s->shown; ++i) {
        struct endpoint *e = io[i] ? interface(bs, io[i], &i2c_id) : 0;
        struct route *r = s->route + i;
        r->available = 0;
        r->matches = 0;
        if (!e || !e->id) {
            s->partial = 1;
            continue;
        }
        r->id = *e->id;
        r->index = e->index;
        r->pci = last_pci(bs, io[i]);
        r->revision = e->revision;
        r->ownership = owner(bs, io[i], &i2c_id);
        r->available = 1;
    }
    s->catalogs = handles(bs, &enumerate_id, bus, 32, &s->partial);
    for (unsigned i = 0; i < s->catalogs; ++i) {
        struct catalog *c = bus[i] ? interface(bs, bus[i], &enumerate_id) : 0;
        if (!c || !c->next) {
            s->partial = 1;
            continue;
        }
        const struct item *item = 0;
        for (unsigned j = 0; j <= 64; ++j) {
            const struct item *prior = item;
            u64 status = c->next(c, &item);
            if (status == 0x800000000000000eULL || (!status && !item)) break;
            if (status || j == 64 || item == prior || !item->id) {
                s->partial = 1;
                break;
            }
            match(s, item, i + 1);
        }
    }
}
