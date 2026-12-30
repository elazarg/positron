/* Read the file again through an independent FAT walk. After the switch
 * there are no calls into the firmware filesystem. */
#define extent fat_extent
#include "../../boot_cycle/volume.h"
#undef extent
enum { NOTE_SIZE = 128 * 1024 };
static u8 notebook[NOTE_SIZE];

static u32 notebook_cluster(void) {
    u32 first = 0;
    for (u32 i = 0; i < 32 && roots[i]; ++i)
        for (u32 j = 0; j < spc; ++j) {
            if (!read_one(data_block(roots[i]) + j)) return 0;
            for (u32 n = 0; n < 512; n += 32) {
                u8 *d = sector + n;
                if (!d[0]) return first;
                if (!same(d, (const u8 *)"POSNOTE BIN", 11)) continue;
                if (first || (d[11] & ~32u) || number(d + 28) != NOTE_SIZE) return 0;
                first = word(d + 26) | (word(d + 20) << 16);
                if (!valid_cluster(first)) return 0;
            }
        }
    return first;
}

static int disjoint(u32 c) {
    if (!valid_cluster(c)) return 0;
    for (u32 i = 0; i < 32 && roots[i]; ++i)
        if (roots[i] == c) return 0;
    u32 b = data_block(c);
    for (u32 i = 0; i < extents_used; ++i)
        if (b >= extents[i].block && b - extents[i].block < extents[i].count) return 0;
    return 1;
}
static int verify(const struct ticket *t, const u8 *expected) {
    cached = extents_used = 0;
    for (u32 i = 0; i < 32; ++i)
        roots[i] = 0;
    if (!partition(t) || !find_file() || !bound(t) || !file_sector(512) || !empty(sector, 512) ||
        !file_sector(1024) || !envelope(sector, 1) || number(sector + 8) != 2 ||
        number(sector + 20) != KEEP_BOOT)
        return 0;
    u32 c = notebook_cluster();
    for (u32 offset = 0; offset < NOTE_SIZE;) {
        if (!disjoint(c)) return 0;
        for (u32 i = 0; i < spc;) {
            u32 n = spc - i > 8 ? 8 : spc - i;
            if (!command(0x28, data_block(c) + i, n * 512)) return 0;
            copy(notebook + offset, sector, n * 512);
            offset += n * 512;
            i += n;
        }
        c = next_cluster(c);
    }
    if (c < 0xffffff8) return 0;
    u8 digest[32];
    sha256(notebook, sizeof(notebook), digest);
    return same(digest, expected, 32);
}
