#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../../bench/power/guest.c"

static void put32(u8 *p, u32 value) {
    for (u32 i = 0; i < 4; ++i) p[i] = value >> (8 * i);
}

static void snapshots(const struct power_map *m) {
    assert(m->base == 239 && m->length == 16);
    struct power_sample s = {7, 239, 0xffff, 3, {31, 1, 1, 2}};
    s.bytes[12] = 1;
    s.bytes[13] = 1;
    put32(s.bytes + 4, 0x40000000);
    put32(s.bytes + 8, 0x7fffffff);
    struct power_view v = read_power(m, &s, 4, 1);
    assert(v.freshness == CURRENT && v.age_ms == 1 && !v.failed);
    assert(v.online == 1 && v.present == 1 && v.flags == 1 && v.unit == 1);
    assert(v.rate == 513 && v.percent == 50); /* percentage needs a wide product */
    assert(read_power(m, &s, 5, 1).freshness == STALE);
    assert(read_power(m, &s, 2, 1).freshness == BAD_TIME);
    assert(read_power(m, 0, 4, 1).freshness == UNAVAILABLE);
    s.attachment++;
    assert(read_power(m, &s, 4, 1).freshness == WRONG_SOURCE);
    s.attachment--;
    for (u32 i = 0; i < 16; ++i) {
        s.valid = 0xffff ^ (1 << i);
        v = read_power(m, &s, 4, 1);
        assert(v.failed == (i == 0 ? READ_STA : i == 12 ? READ_PSR :
                           (i >= 8 && i <= 13) ? READ_INFO : READ_BST));
        assert(v.percent == (i == 12 ? 50 : UNKNOWN));
        assert(v.online == (i == 12 ? UNKNOWN : 1));
    }
    s.valid = 0xffff;
    s.bytes[0] = 15;
    v = read_power(m, &s, 4, 1);
    assert(v.present == 0 && v.percent == UNKNOWN && v.flags == UNKNOWN);
    s.bytes[0] = 63;
    assert(read_power(m, &s, 4, 1).present == UNKNOWN);
    s.bytes[0] = 31;
    for (u32 i = 0; i <= 255; ++i) {
        s.bytes[1] = i;
        v = read_power(m, &s, 4, 1);
        assert(v.flags == (i >= 16 || (i & 3) == 3 ? UNKNOWN : i));
    }
    s.bytes[1] = 5;
    s.bytes[13] = 2;
    v = read_power(m, &s, 4, 1);
    assert(v.flags == 5 && v.unit == UNKNOWN && v.percent == UNKNOWN);
    s.bytes[13] = 0;
    put32(s.bytes + 4, 0);
    put32(s.bytes + 8, 0);
    assert(read_power(m, &s, 4, 1).percent == UNKNOWN);
    put32(s.bytes + 8, 0x80000000);
    assert(read_power(m, &s, 4, 1).percent == UNKNOWN);
    put32(s.bytes + 8, 5000);
    assert(read_power(m, &s, 4, 1).percent == 0);
    put32(s.bytes + 4, 5000);
    assert(read_power(m, &s, 4, 1).percent == 100);
    put32(s.bytes + 4, 5001);
    assert(read_power(m, &s, 4, 1).percent == UNKNOWN);
    put32(s.bytes + 4, 0xffffffff);
    assert(read_power(m, &s, 4, 1).remaining == UNKNOWN);
}

static void repair(u8 *table, u32 n) {
    table[9] = 0;
    u8 sum = 0;
    for (u32 i = 0; i < n; ++i) sum += table[i];
    table[9] = -sum;
}

/* Only this aligned page is in the simulated firmware memory map. */
static _Alignas(4096) u8 page[4096];
static u32 type = 9;

static u64 fake_map(u64 *size, void *p, u64 *key, u64 *step, u32 *version) {
    const u64 descriptor[] = {type, (u64)page, 0, 1, 0, 0};
    assert(*size >= sizeof(descriptor));
    *key = 1;
    *size = *step = sizeof(descriptor);
    *version = 1;
    memcpy(p, descriptor, sizeof(descriptor));
    return 0;
}

static void put64(u8 *p, u64 value) {
    put32(p, value);
    put32(p + 4, value >> 32);
}

static void firmware(const u8 *table, u32 n) {
    struct services bs = {.memory = fake_map};
    struct entry entry = {0x11d3e4f18868e871ULL, 0x81883cc7800022bcULL, page};
    struct full_system sys = {.prefix = {.header.size = sizeof(sys), .bs = &bs},
                              .count = 1, .entries = &entry};
    assert(efi_main(0, 0) == UNSUPPORTED);
    assert(efi_main(0, &sys) == UNSUPPORTED);
    sys.prefix.header.signature = 0x5453595320494249ULL;
    bs.header.signature = 0x56524553544f4f42ULL;
    bs.header.size = sizeof(bs);
    assert(efi_main(0, &sys) == UNSUPPORTED); /* No console services. */
    struct power_map m;
    efi = &sys.prefix;
    u8 *x = page + 64, *p = page + 128;
    memcpy(page, "RSD PTR ", 8);
    page[15] = 2;
    put32(page + 20, 36);
    put64(page + 24, (u64)x);
    for (u32 i = 0; i < 20; ++i) if (i != 8) page[8] -= page[i];
    for (u32 i = 0; i < 36; ++i) if (i != 32) page[32] -= page[i];
    memcpy(x, "XSDT", 4);
    put32(x + 4, 44);
    put64(x + 36, (u64)p);
    repair(x, 44);
    assert(n <= sizeof(page) - 128);
    memcpy(p, table, n);
    memcpy(p + 10, "POSITRPWRSENSE", 14);
    repair(p, n);
    assert(discover(&sys, &m));
    type = 7;
    assert(!discover(&sys, &m) && !m.attachment);
    type = 10;
    assert(discover(&sys, &m));
    page[32]++;
    assert(!discover(&sys, &m));
    page[32]--;
    x[9]++;
    assert(!discover(&sys, &m));
    x[9]--;
    put32(p + 4, 4096);
    assert(!discover(&sys, &m));
    put32(p + 4, n);
    put32(x + 4, 52);
    put64(x + 44, (u64)p);
    repair(x, 52);
    assert(!discover(&sys, &m));
    put64(x + 44, ~(u64)0);
    repair(x, 52);
    assert(!discover(&sys, &m));
    efi = 0;
}

int main(int argc, char **argv) {
    u8 table[POWER_TABLE_MAX], copy[POWER_TABLE_MAX];
    struct power_map map;
    u32 n = fread(table, 1, sizeof(table), stdin);
    assert(argc == 2 && bind_power(&map, 7, table, n));
    assert(map.extended == (u32)(argv[1][0] - '0'));
    firmware(table, n);
    snapshots(&map);
    assert(!bind_power(&map, 0, table, n) && !map.attachment);
    assert(!bind_power(&map, 7, table, POWER_TABLE_MAX + 1));
    for (u32 i = 0; i < n; ++i) {
        memcpy(copy, table, n);
        if (i >= 36) {
            put32(copy + 4, i);
            repair(copy, i);
        }
        assert(!bind_power(&map, 7, copy, i));
    }
    /* Check failures clear a previous binding. Keep checksums and lengths
     * valid when testing grammar and unsupported dependencies. */
    const char *changes[][2] = {
        {"BANK\x03", "BANK\x01"}, {"BANK\x01", "BANK\x11"},
        {"CELL\x08", "LOAD\x08"}, {"VOLT\x10", "VOLT\x20"},
        {"_PSR", "_BST"}, {"_HID", "_CID"}, {"ACPI0003", "ACPI0004"},
        {"\xa4" "CORD", "\x70" "CORD"}, {"\xa4" "CORD", "\xa4" "LOST"},
        {"STATLOADLEFT", "STATLOADJACK"}, {"PACK", "JACK"}, {"\\_SB_", "\\_PR_"},
    };
    for (u32 k = 0; k < sizeof(changes) / sizeof(changes[0]); ++k) {
        memcpy(copy, table, n);
        u32 len = strlen(changes[k][0]), at = 36;
        while (at + len <= n && memcmp(copy + at, changes[k][0], len)) ++at;
        assert(at + len <= n && len == strlen(changes[k][1]));
        memcpy(copy + at, changes[k][1], len);
        repair(copy, n);
        assert(bind_power(&map, 7, table, n));
        assert(!bind_power(&map, 8, copy, n) && !map.attachment);
        struct power_sample sample = {0};
        assert(read_power(&map, &sample, 0, 0).freshness == UNAVAILABLE);
    }
    for (u32 i = 36; i < n; ++i) {
        for (u32 bit = 0; bit < 8; ++bit) {
            memcpy(copy, table, n);
            copy[i] ^= 1u << bit;
            assert(!bind_power(&map, 7, copy, n));
            repair(copy, n);
            if (bind_power(&map, 7, copy, n)) {
                struct power_sample sample = {7, map.base, ~0u, 0, {0}};
                (void)read_power(&map, &sample, 0, 0);
            }
        }
    }
}
