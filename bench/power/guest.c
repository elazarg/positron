/* Disposable UEFI lab. The only observations are an injected SSDT and
 * hexadecimal snapshots on the text console. A table can never supply an
 * address for an I/O instruction. */
#include "power.h"
#include "../../gate/x86/portable/efi.h"

struct entry { u64 low, high; const u8 *table; };
struct full_system { struct system prefix; u64 count; const struct entry *entries; };
OFFSET(full_system, count, 104);

static u64 memory[16384], stride, bytes;
static struct system *efi;

static u64 le(const u8 *p, u32 size) {
    u64 value = 0;
    for (u32 i = 0; i < size; ++i) value |= (u64)p[i] << (i * 8);
    return value;
}

static int checked(const u8 *p, u32 n) {
    u64 a = (u64)p;
    if (!a || a > (1ULL << 47) - n) return 0;
    for (u64 i = 0; i < bytes; i += stride) {
        const u64 *d = memory + i / 8;
        if (((u32)d[0] == 9 || (u32)d[0] == 10) && d[1] && !(d[1] & 4095) &&
            d[3] <= (1ULL << 35) && a >= d[1] && a - d[1] + n <= d[3] * 4096)
            return 1;
    }
    return 0;
}

static int checksum(const u8 *p, u32 n) {
    u8 sum = 0;
    for (u32 i = 0; i < n; ++i) sum += p[i];
    return !sum;
}

/* Follow the firmware's ACPI 2.0 entry and XSDT. Only one explicitly
 * labelled test SSDT may supply the grammar. Ignore unrelated AML. */
static int discover(struct full_system *sys, struct power_map *m) {
    u64 key;
    u32 revision;
    m->attachment = 0;
    bytes = sizeof(memory);
    if (sys->prefix.header.size < sizeof(*sys) || sys->count > 1024 || !sys->entries ||
        efi->bs->memory(&bytes, memory, &key, &stride, &revision) ||
        revision != 1 || bytes > sizeof(memory) || stride < 40 ||
        stride % 8 || bytes % stride) return 0;
    const u8 *r = 0, *selected = 0;
    for (u64 i = 0; i < sys->count; ++i) {
        const struct entry *e = &sys->entries[i];
        if (e->low == 0x11d3e4f18868e871ULL && e->high == 0x81883cc7800022bcULL) {
            if (r || !e->table) return 0;
            r = e->table;
        }
    }
    if (!checked(r, 36) || le(r, 8) != 0x2052545020445352ULL || r[15] < 2 ||
        le(r + 20, 4) != 36 || !checksum(r, 20) || !checksum(r, 36)) return 0;
    const u8 *x = (const u8 *)le(r + 24, 8);
    if (!checked(x, 36) || le(x, 4) != 0x54445358) return 0;
    u32 n = le(x + 4, 4);
    if (n < 36 || n > 36 + 256 * 8 || (n - 36) % 8 ||
        !checked(x, n) || !checksum(x, n)) return 0;
    for (u32 i = 36; i < n; i += 8) {
        const u8 *p = (const u8 *)le(x + i, 8);
        if (!checked(p, 36)) return 0;
        if (le(p, 4) != 0x54445353 || le(p + 10, 6) != 0x525449534f50ULL ||
            le(p + 16, 8) != 0x45534e4553525750ULL) continue; /* POSITR PWRSENSE */
        if (selected) return 0;
        selected = p;
    }
    if (!selected) return 0;
    n = le(selected + 4, 4);
    return n <= POWER_TABLE_MAX && checked(selected, n) && bind_power(m, 1, selected, n);
}

/* The harness reads the same text as a person at the terminal. */
static u16 line[192];
static u32 length;
static void emit(const char *text) {
    while (*text && length + 1 < sizeof(line) / sizeof(line[0]))
        line[length++] = (u8)*text++;
}
static void decimal(u32 value) {
    char s[11];
    u32 end = 10;
    s[end] = 0;
    do { s[--end] = '0' + value % 10; value /= 10; } while (value);
    emit(s + end);
}
static void quantity(u32 value) {
    if (value == UNKNOWN) emit("?");
    else decimal(value);
}
static void finish(void) {
    emit("#\r\n");
    line[length] = 0;
    efi->out->show(efi->out, line);
    length = 0;
}
static void report(struct power_view v) {
    emit("@");
    if (v.freshness == STALE) emit("stale");
    else if (v.freshness == WRONG_SOURCE) emit("wrong source");
    else if (v.freshness == BAD_TIME) emit("bad time");
    else if (v.freshness != CURRENT) emit("unavailable");
    else {
        emit(v.online == UNKNOWN ? "AC ?" : v.online ? "AC online" : "AC offline");
        if (v.present != 1) emit(v.present ? " battery ?" : " battery absent");
        else {
            emit(v.flags == UNKNOWN ? " state ?" : v.flags & 1 ? " discharging" :
                 v.flags & 2 ? " charging" : " idle");
            if (v.flags != UNKNOWN && v.flags & 4) emit(" critical");
            if (v.flags != UNKNOWN && v.flags & 8) emit(" limited");
            emit(" "); quantity(v.percent); emit("%");
            if (v.unit != UNKNOWN) {
                emit(" "); quantity(v.remaining); emit("/"); quantity(v.full);
                emit(v.unit ? " mAh " : " mWh "); quantity(v.rate); emit(v.unit ? " mA" : " mW");
            }
        }
        if (v.failed) emit(" failed");
        if (v.failed & READ_PSR) emit(" _PSR");
        if (v.failed & READ_STA) emit(" _STA");
        if (v.failed & READ_INFO) emit(" info");
        if (v.failed & READ_BST) emit(" _BST");
    }
    if (v.freshness == STALE || v.freshness == CURRENT) {
        emit(" age "); decimal((u32)v.age_ms); emit("ms");
    }
    finish();
}

static int next(void) {
    u64 index;
    struct key k;
    while (!efi->bs->wait(1, &efi->in->wait, &index))
        if (!efi->in->read(efi->in, &k)) return k.code;
    return -1;
}
static int hex(u32 digits, u32 *value) {
    *value = 0;
    while (digits--) {
        int c = next();
        if (c >= '0' && c <= '9') c -= '0';
        else if (c >= 'a' && c <= 'f') c -= 'a' - 10;
        else return 0;
        *value = *value * 16 + c;
    }
    return 1;
}

u64 efi_main(void *app, struct full_system *sys) {
    (void)app;
    if (!sys || sys->prefix.header.size < sizeof(*sys) ||
        sys->prefix.header.signature != 0x5453595320494249ULL) return UNSUPPORTED;
    efi = &sys->prefix;
    if (!efi->bs || efi->bs->header.size < sizeof(*efi->bs) ||
        efi->bs->header.signature != 0x56524553544f4f42ULL ||
        !efi->bs->memory || !efi->bs->wait || !efi->out || !efi->out->show ||
        !efi->in || !efi->in->read || !efi->in->wait) return UNSUPPORTED;
    struct power_map m;
    if (!discover(sys, &m)) {
        emit("@unsupported"); finish();
        return UNSUPPORTED;
    }
    emit(m.extended ? "@_BIX " : "@_BIF ");
    decimal(m.base); emit("+"); decimal(m.length); finish();
    while (next() == ':') {
        struct power_sample s;
        u32 at, now, value;
        if (!hex(8, &s.attachment) || !hex(2, &s.base) || !hex(8, &s.valid) ||
            !hex(8, &at) || !hex(8, &now)) return UNSUPPORTED;
        s.at_ms = at;
        for (u32 i = 0; i < m.length; ++i) {
            if (!hex(2, &value)) return UNSUPPORTED;
            s.bytes[i] = value;
        }
        if (next() != '.') return UNSUPPORTED;
        report(read_power(&m, &s, now, 5000));
    }
    return 0;
}
