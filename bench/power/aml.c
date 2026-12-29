/* ACPI 6.5 §20. Recognize one closed SSDT grammar. No AML execution,
 * instruction search, conditional paths, external objects or writes. */
#include "power.h"

struct cursor { const u8 *p; u32 n; };
struct field { u32 name; u8 offset, width; };
struct scope {
    u32 count, region;
    struct field field[POWER_BYTES];
};

static int take(struct cursor *c, const char *bytes, u32 size) {
    if (size > c->n) return 0;
    for (u32 i = 0; i < size; ++i)
        if (c->p[i] != (u8)bytes[i]) return 0;
    c->p += size;
    c->n -= size;
    return 1;
}
#define TOKEN(c, s) take(c, s, sizeof(s) - 1)

static u32 little(const u8 *p, u32 n) {
    u32 value = 0;
    for (u32 i = 0; i < n; ++i) value |= (u32)p[i] << (8 * i);
    return value;
}

/* Inclusive PkgLength. At most two bytes for a table of this size. */
static int body(struct cursor *c, struct cursor *part) {
    if (!c->n) return 0;
    u32 len = c->p[0], header = 1;
    if (len > 63) {
        if (len >> 4 != 4 || c->n < 2) return 0;
        len = (len & 15) | c->p[1] << 4;
        header = 2;
    }
    if (len < header || len > c->n) return 0;
    *part = (struct cursor){c->p + header, len - header};
    c->p += len;
    c->n -= len;
    return 1;
}

/* User names start with a letter. No shadowing of predefined objects. */
static u32 name(struct cursor *c) {
    if (c->n < 4) return 0;
    for (u32 i = 0; i < 4; ++i) {
        u8 x = c->p[i];
        if (!(x >= 'A' && x <= 'Z') && !(i && (x == '_' || (x >= '0' && x <= '9'))))
            return 0;
    }
    u32 id = little(c->p, 4);
    c->p += 4;
    c->n -= 4;
    return id;
}

static int integer(struct cursor *c, u32 *value) {
    if (!c->n) return 0;
    u8 op = *c->p;
    if (op < 2) *value = op;
    else {
        if (op < 10 || op > 12) return 0;
        u32 n = 1u << (op - 10);
        if (n >= c->n) return 0;
        *value = little(c->p + 1, n);
        c->p += n;
        c->n -= n;
    }
    c->p++;
    c->n--;
    return 1;
}

static const struct field *lookup(const struct scope *s, u32 id) {
    for (u32 i = 0; i < s->count; ++i)
        if (id == s->field[i].name) return s->field + i;
    return 0;
}

static int fields(struct cursor *c, struct scope *s, struct power_map *m) {
    struct cursor f;
    if (!TOKEN(c, "\x5b\x80") || !(s->region = name(c)) || !TOKEN(c, "\x03") ||
        !integer(c, &m->base) || !integer(c, &m->length) ||
        !m->length || m->length > POWER_BYTES || m->base > 256 - m->length ||
        !TOKEN(c, "\x5b\x81") || !body(c, &f) || name(&f) != s->region ||
        !TOKEN(&f, "\x01")) return 0; /* ByteAcc, NoLock, Preserve */
    u32 offset = 0;
    while (f.n) {
        u32 id = name(&f);
        if (!id || id == s->region || lookup(s, id) || !f.n) return 0;
        u32 bits = *f.p++;
        f.n--;
        if ((bits != 8 && bits != 16 && bits != 32) ||
            offset + bits / 8 > m->length) return 0;
        s->field[s->count++] = (struct field){id, offset, bits / 8};
        offset += bits / 8;
    }
    return offset == m->length;
}

static int source(struct cursor *c, const struct scope *s, struct source *src,
                  u32 *mask) {
    *src = (struct source){0};
    if (integer(c, &src->literal)) return 1;
    const struct field *f = lookup(s, name(c));
    if (!f) return 0;
    src->offset = f->offset;
    src->width = f->width;
    if (mask) *mask |= ((1u << f->width) - 1) << f->offset;
    return 1;
}

static int method(struct cursor *device, struct cursor *ret) {
    return TOKEN(device, "\x14") && body(device, ret);
}

static int package(struct cursor *c, struct cursor *pkg) {
    return TOKEN(c, "\x00\xa4\x12") && body(c, pkg) && !c->n;
}

static int text(struct cursor *c) {
    if (!TOKEN(c, "\x0d")) return 0;
    while (c->n) {
        u8 x = *c->p++;
        c->n--;
        if (!x) return 1;
        if (x > 127) return 0;
    }
    return 0;
}

static int information(struct cursor *device, const struct scope *s, struct power_map *m) {
    struct cursor ret, pkg;
    if (!method(device, &ret)) return 0;
    m->extended = TOKEN(&ret, "_BIX");
    if (!m->extended && !TOKEN(&ret, "_BIF")) return 0;
    if (!package(&ret, &pkg)) return 0;
    u32 revision = 0;
    if (m->extended) {
        if (!pkg.n) return 0;
        u32 count = *pkg.p++;
        pkg.n--;
        if (!integer(&pkg, &revision) || revision > 1 || count != 20 + revision) return 0;
    } else if (!TOKEN(&pkg, "\x0d")) return 0;
    m->info_bytes = 0;
    for (u32 i = 0; i < (m->extended ? 15u : 9u); ++i) {
        struct source unused;
        struct source *part = i == 0 ? &m->unit : i == 2 ? &m->full : &unused;
        if (!source(&pkg, s, part, &m->info_bytes)) return 0;
        /* Only rechargeable packs. A primary cell can report percentages
         * directly in fields that normally hold mWh or mAh. */
        if (i == 3 && (part->width || part->literal != 1)) return 0;
    }
    for (u32 i = 0; i < 4; ++i)
        if (!text(&pkg)) return 0;
    if (revision && !TOKEN(&pkg, "\x00")) return 0; /* non-swappable */
    return !pkg.n;
}

static int device(struct cursor *c, const struct scope *s, struct cursor *d, u32 *id) {
    return TOKEN(c, "\x5b\x82") && body(c, d) && (*id = name(d)) &&
           *id != s->region && !lookup(s, *id) && TOKEN(d, "\x08_HID");
}

static int devices(struct cursor *c, const struct scope *s, struct power_map *m) {
    struct cursor d, ret, pkg;
    u32 adapter, battery;
    if (!device(c, s, &d, &adapter) || !TOKEN(&d, "\x0d" "ACPI0003\0\x08_STA") ||
        !integer(&d, &m->adapter_status) ||
        !method(&d, &ret) || !TOKEN(&ret, "_PSR\x00\xa4") ||
        !source(&ret, s, &m->online, 0) || ret.n || d.n) return 0;
    if (!device(c, s, &d, &battery) || battery == adapter ||
        !TOKEN(&d, "\x0c\x41\xd0\x0c\x0a") || /* EisaId("PNP0C0A") */
        !method(&d, &ret) || !TOKEN(&ret, "_STA\x00\xa4") ||
        !source(&ret, s, &m->bay_status, 0) || ret.n || !information(&d, s, m) ||
        !method(&d, &ret) || !TOKEN(&ret, "_BST") || !package(&ret, &pkg) ||
        !TOKEN(&pkg, "\x04")) return 0;
    struct source voltage;
    m->status_bytes = 0;
    return source(&pkg, s, &m->flags, &m->status_bytes) &&
           source(&pkg, s, &m->rate, &m->status_bytes) &&
           source(&pkg, s, &m->remaining, &m->status_bytes) &&
           source(&pkg, s, &voltage, &m->status_bytes) && !pkg.n && !d.n && !c->n;
}

int bind_power(struct power_map *m, u32 attachment, const u8 *p, u32 n) {
    m->attachment = 0;
    if (!attachment || !p || n < 36 || n > POWER_TABLE_MAX || little(p + 4, 4) != n)
        return 0;
    u8 sum = 0;
    for (u32 i = 0; i < n; ++i) sum += p[i];
    struct cursor table = {p, n};
    if (sum || !TOKEN(&table, "SSDT") || p[8] != 2) return 0;
    struct cursor aml = {p + 36, n - 36}, inner;
    struct scope s;
    s.count = 0;
    if (!TOKEN(&aml, "\x10") || !body(&aml, &inner) || aml.n ||
        !TOKEN(&inner, "\\_SB_") || !fields(&inner, &s, m) || !devices(&inner, &s, m))
        return 0;
    m->attachment = attachment;
    return 1;
}
