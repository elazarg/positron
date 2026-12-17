#include "../../bench/wifi_yield.c"
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static u32 unit[64];
static struct owner good;

/* The layout the translation program leaves behind. */
static void build(void) {
    memset((void *)p,0,(TABLES+1)*4096);
    u64 data=(u64)p[7];
    p[0][0]=(u64)p[2]|1;
    p[2][WIFI*2]=(u64)p[3]|1;
    for (u32 i=0; i<4; i++) p[3+i][(data>>(39-9*i))&511]=(u64)p[4+i]|3;
    good=(struct owner){MAGIC,(u64)p,data,0,WIFI,HELD};
    *(u64 *)(unit+8)=(u64)p;
}
static volatile u64 *check(struct owner o) { return adopt(&o,p); }

int main(void) {
    p=aligned_alloc(4096,(TABLES+1)*4096);
    assert(p && (u64)p>>47==0);
    vtd=unit;
    build();
    u64 data=good.page;
    volatile u64 *slot=&p[6][(data>>12)&511];
    assert(check(good)==slot);
    /* The unit must still use these tables. */
    *(u64 *)(unit+8)+=4096;
    assert(!check(good));
    *(u64 *)(unit+8)=(u64)p;

    struct owner o=good;
    o.magic++;
    assert(!check(o));
    for (u32 state=0; state<8; state++) {
        o=good;
        o.state=state;
        assert(!check(o)==(state!=HELD));
    }
    o=good;
    o.requester=0;
    assert(!check(o));
    o=good;
    o.device=1;
    assert(!check(o));
    o=good;
    o.root+=4096;
    assert(!check(o));
    /* Unaligned, a table, the guard and the record. */
    u64 pages[]={data+8,(u64)p[6],(u64)p[8],(u64)p[TABLES]};
    for (u32 i=0; i<4; i++) {
        o=good;
        o.page=pages[i];
        assert(!check(o));
    }
    /* Each entry on the fixed path, absent or pointing elsewhere. */
    volatile u64 *path[]={&p[0][0],&p[2][WIFI*2],&p[3][(data>>39)&511],
                          &p[4][(data>>30)&511],&p[5][(data>>21)&511],slot};
    for (u32 i=0; i<6; i++) {
        u64 saved=*path[i];
        u64 wrong[]={0,saved&~1ull,saved^2,saved+4096,(u64)p[8]|3};
        for (u32 j=0; j<5; j++) {
            *path[i]=wrong[j];
            assert(wrong[j]==saved || !check(good));
        }
        *path[i]=saved;
        assert(check(good)==slot);
    }

    /* Transfer completion without a stop acknowledgement. */
    static u32 regs[16];
    csr=regs;
    tick=1000;
    regs[FH]=1;
    leaf=slot;
    own=&good;
    u64 entry=*leaf;
    assert(retire(1000) && !report.stopped);
    assert(good.state==QUARANTINED && *leaf==entry && claim());
    /* Only a page the unit has refused the radio may be taken. */
    own=&good;
    for (u32 state=0; state<8; state++) {
        good.state=state;
        good.requester=0;
        assert(!claim()==(state==FREE));
        good.state=FREE;
        good.requester=WIFI;
        assert(claim());
    }
    good.requester=0;
    good.state=FREE;
    assert(!claim() && good.state==HELD && p[7][0]==0x0123456789abcdefull &&
           p[7][511]==0x0123456789abcdefull+511 && p[8][0]==0);
    free((void *)p);
    return 0;
}
