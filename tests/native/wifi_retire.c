#include "../../bench/wifi_retire.c"
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static u64 (*p)[512];
static struct owner good;

/* The layout the driver trial leaves behind. */
static void build(void) {
    memset(p,0,(TABLES+1)*4096);
    u64 data=(u64)p[6];
    p[0][0]=(u64)p[1]|1;
    p[1][EDU*2]=(u64)p[2]|1;
    for (u32 i=0; i<4; i++) p[2+i][(data>>(39-9*i))&511]=(u64)p[3+i]|3;
    good=(struct owner){MAGIC,(u64)p,data,0x1000,EDU,HELD};
}
static volatile u64 *check(struct owner o) { return adopt(&o,(u64)p,(u64)p,0x1000); }

int main(void) {
    p=aligned_alloc(4096,(TABLES+1)*4096);
    assert(p && (u64)p>>47==0);
    build();
    u64 data=good.page, *slot=&p[5][(data>>12)&511];
    assert(check(good)==slot);
    assert(!adopt(&good,(u64)p,(u64)p+4096,0x1000));
    assert(!adopt(&good,(u64)p,(u64)p,0x2000));

    struct owner o=good;
    o.magic++;
    assert(!check(o));
    for (u32 state=0; state<8; state++) {
        o=good;
        o.state=state;
        assert(!check(o)==(state!=HELD));
    }
    o=good;
    o.requester=XHCI;
    assert(!check(o));
    o=good;
    o.root+=4096;
    assert(!check(o));
    /* Unaligned, a table, the guard, the record and beyond the area. */
    u64 pages[]={data+8,(u64)p[5],(u64)p[7],(u64)p[TABLES],(u64)p-4096,0};
    for (u32 i=0; i<sizeof(pages)/sizeof(*pages); i++) {
        o=good;
        o.page=pages[i];
        assert(!check(o));
    }

    /* Each entry on the path, absent or pointing outside the area. */
    u64 *path[]={&p[0][0],&p[1][EDU*2],&p[2][(data>>39)&511],&p[3][(data>>30)&511],
                 &p[4][(data>>21)&511]};
    for (u32 i=0; i<5; i++) {
        u64 saved=*path[i];
        *path[i]=saved&~1ull;
        assert(!check(good));
        *path[i]=(u64)p[TABLES]|3;
        assert(!check(good));
        *path[i]=((u64)p-4096)|3;
        assert(!check(good));
        *path[i]=saved;
        assert(check(good)==slot);
    }
    /* The leaf must map exactly this page for reading and writing. */
    u64 leaves[]={0,data|1,data|2,(u64)p[7]|3,data|7};
    for (u32 i=0; i<5; i++) {
        *slot=leaves[i];
        assert(!check(good));
    }
    *slot=data|3;
    assert(check(good)==slot);
    free(p);
    return 0;
}
