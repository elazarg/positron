/* UEFI 2.10, section 3.1.2. A short HD path names a partition rather
 * than a physical socket. Only accept the complete MBR node followed by
 * the exact removable loader and one end node. This predicate authorizes
 * nothing by itself. The maintenance service must still check the live
 * USB device, its partition, signed slots and volume markers. */
#ifndef POS_DEV_PARTITION
#define POS_DEV_PARTITION
#include "../../tools/boot_cycle/path.h"

static inline int short_partition(const struct ticket *t, const u8 *p, u32 len) {
    struct ticket seen = {0};
    return t && t->path && p && len >= 46 && boot_partition(&seen, t->path, t->path_size) &&
           seen.path_size == t->path_size && seen.disk == t->disk && seen.sectors == t->sectors &&
           seen.port == t->port && same(p, t->path + t->path_size - 46, 42);
}

static inline int short_loader(const u8 *p, u32 len) {
    static const u16 loader[] = u"\\EFI\\BOOT\\BOOTX64.EFI";
    if (!p || len != 42 + 4 + sizeof(loader) + 4 || !path_end(p + len - 4) ||
        word(p + 42) != 0x0404 || word(p + 44) != 4 + sizeof(loader))
        return 0;
    for (u32 i = 0; i < sizeof(loader) / 2; ++i) {
        u32 c = word(p + 46 + i * 2);
        if (c >= 'a' && c <= 'z') c -= 'a' - 'A';
        if (c != loader[i]) return 0;
    }
    return 1;
}

static inline int short_option(const struct ticket *t, const u8 *data, u32 n) {
    if (!data || n < 12 || !(number(data) & 1) || (number(data) & 0x1f00)) return 0;
    u32 len = word(data + 4), pos = 6;
    while (pos + 2 <= n && word(data + pos)) pos += 2;
    if (pos + 2 > n || len > n - pos - 2) return 0;
    /* OptionalData follows the declared path list. The development
     * entry ignores load options. The entire option, including that
     * suffix, is bound into the restart comparison. */
    const u8 *p = data + pos + 2;
    return short_partition(t, p, len) && short_loader(p, len);
}
#endif
