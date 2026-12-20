/* Only the first three sectors, the last sector and the two payload windows
 * of POSBOOT.UPD have meanings. No caller supplies a sector or a path. */
#ifndef POS_BOOT_FORMAT_H
#define POS_BOOT_FORMAT_H
#include "ble/seed.h"

enum {
    BLOCK_BYTES=512, FILE_BYTES=8*1024*1024, WINDOW=FILE_BYTES/2-4096,
    TRIAL_BOOT=1, KEEP_BOOT=2, RESCUE=2, PATH_CAP=512, NO_BOOT=65536
};
#define TICKET_MAGIC 0x31544b5449534f50ULL /* POSITKT1 */
struct ticket {
    u64 magic;
    u8 *running, *work;
    struct runtime_services *rt;
    const u8 *path;
    u32 path_size, disk, sectors, sequence, length, slot, kind, port;
    u8 binding[32];
    u32 boot, reserved[5];
};
_Static_assert(sizeof(struct ticket)==128,"handoff ABI");

static inline u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }
static inline void store32(u8 *p,u32 x) { put(p,x); put(p+2,x>>16); }
static inline int same(const u8 *a,const u8 *b,u32 n) {
    for (u32 i=0;i<n;i++) if (a[i]!=b[i]) return 0;
    return 1;
}
static inline int empty(const u8 *p,u32 n) {
    for (u32 i=0;i<n;i++) if (p[i]) return 0;
    return 1;
}
static inline u32 payload(u32 slot) { return 4096+slot*WINDOW; }
static inline int envelope(const u8 *p,u32 slot) {
    return slot<2 && same(p,(const u8 *)"POSBOOT1",8) &&
        number(p+8) && number(p+12)>=512 && number(p+12)<=WINDOW &&
        !(number(p+12)%BLOCK_BYTES) && number(p+16)==slot &&
        (number(p+20)==TRIAL_BOOT || number(p+20)==KEEP_BOOT) &&
        empty(p+312,512-312);
}
#endif
