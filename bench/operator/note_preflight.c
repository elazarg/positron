/* Guest-only companion. Use the measured board survey, then check the
 * cold-boot firmware cache from the same service. No cache writes. */
#define positron board_entry
#include "../wifi_board.c"
#undef positron

enum { START_PAGE=64, BYTES=1519568, CHUNK=32768, PARTS=(BYTES+CHUNK-1)/CHUNK };
_Static_assert((440-START_PAGE)*4096>=BYTES,"reserved cache");

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) {
        if (page!=0x53564331 || api->config(0)!=0x000d1b36 || scan(api) ||
            result.board!=2 || result.staging_bytes<BYTES) return -1;
        return page;
    }
    if (op==TICK || op==PAUSE) return 0;
    if (op!=REPORT) return -1;
    if (page==14 && n>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (page==24) return board_entry(api,op,page,dst,n);
    if (page<25 || page>37 || n<128) return -1;
    u64 base=(u64)api->hardware-0x2dc9b8;
    if (*(volatile const u32 *)(base+0x2e7064)>START_PAGE) return -1;
    const u8 *cache=(const void *)(base+0x2f9000+START_PAGE*4096);
    void (*hash)(const u8 *,u32,u8 *)=(void *)(base+0x81a0);
    if (page==37) { hash(cache,BYTES,dst); return 32; }
    u32 first=4*(page-25),used=0;
    for (u32 i=first;i<PARTS && i<first+4;i++) {
        u32 left=BYTES-i*CHUNK;
        hash(cache+i*CHUNK,left<CHUNK ? left : CHUNK,dst+used);
        used+=32;
    }
    return used;
}
