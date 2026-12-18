#ifndef POS_VERSION
#define POS_VERSION 45
#endif
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <string.h>

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static u32 regs[0x2000/4],unit[32];

/* For the parser test only, expose the input to the comparator. */
static void identity(const u8 *in,u32 length,u8 *digest) {
    assert(length==22);
    memset(digest,0,32);
    memcpy(digest,in,length);
}

int main(void) {
    p=pages;
    vtd=unit;
    csr=regs;
    tick=10000;
    regs[GP]=0x0804000d;
    unit[7]=0xc0000000;
    profile.stage=3;
    profile.count=51;
    profile.country=0x3030;
    profile.source=7;
#if DIRECT
    u32 *flags=&profile.channel_1;
    u32 mask=0x111;
    *flags=0x109;
    assert(!can_listen());
    profile.valid_24=1;
    assert(can_listen());
    *flags=0x101;
#else
    u32 *flags=&profile.channel_36;
    u32 mask=0x119;
    *flags=0xf61;
#endif
    assert(can_listen());
    for (u32 bit=1;bit<=256;bit*=2) if (bit&mask) {
        *flags^=bit;
        assert(!can_listen());
        *flags^=bit;
    }
    profile.source=0;
    assert(!can_listen());
    profile.source=7;
    u32 *c=(void *)pages[7];
    memset(c,0xff,4096);
    assert(phy_descriptor(16)==0x10000c && c[0]==0x10010c && c[1]==88);
    assert(c[2]>>26==1 && c[10]==0 && c[11]==(DIRECT ? 1 : 36));
    for (u32 i=12;i<24;i++) assert(!c[i]);
    assert(phy_descriptor(17)==0x11000d && c[0]==0x11010d && c[1]==1688);
    for (u32 i=0;i<1688/4;i++) {
        u32 expected=i==2 ? 6 : i==3 ? 12 : i==4 ? 0x0200000a : i==5 ? 0x012c000a :
            i==10 ? 6 : i==11 ? 220 : i==12 ? 256 :
            i==14 ? (DIRECT ? 0x101 : 0x124) : i==117 ? 65536 : 0;
        assert(c[2+i]==expected);
    }

    beacon_hash=identity;
    for (u32 i=0;i<48;i++) target[i]=0;
    target[32]=2;
    u32 *r=(void *)pages[12];
    r[0]=4;
    r[1]=0x11010d;
    r[16]=4+48+36;
    r[17]=0x800000c1;
    u32 *d=r+18;
    d[0]=36;
    d[3]=3;
    d[8]=(DIRECT ? 1u : 36u)<<16;
    u8 *m=(void *)(d+12);
    m[0]=0x80;
    memset(m+4,255,6);
    m[10]=m[16]=2;
    m[32]=100;
    match_beacon(d,83);
    for (u32 i=0;i<3;i++) {
        u32 *field=i==0 ? d : i==1 ? d+3 : d+8;
        u32 toggle=i==0 ? 1 : i==1 ? 2 : 1u<<16;
        *field^=toggle;
        match_beacon(d,84);
        *field^=toggle;
    }
    u32 offsets[]={0,1,4,10,16,32};
    for (u32 i=0;i<6;i++) {
        u8 keep=m[offsets[i]];
        m[offsets[i]]=i==1 ? 1 : 0;
        match_beacon(d,84);
        m[offsets[i]]=keep;
    }
    target[32]=4;
    match_beacon(d,84);
    assert(!beacon.matched && !beacon.interval);
    target[32]=2;
    phy.consumed=17;
    ((u32 *)pages[10])[17]=2;
    ((u32 *)pages[10])[18]=3;
    pages[10][256]=19;
    u32 *done=(void *)pages[13];
    done[0]=20;
    done[1]=0x8000010f;
    done[3]=1<<16;
    assert(!phy_receive(0x11000d));
    assert(beacon.ack && beacon.matched==1 && beacon.interval==100 && beacon.complete==1);
    assert(beacon.delivery==15);
    assert(!beacon_event(done[1],done+2,16));
    beacon.complete=0;
    assert(!beacon_event(done[1],done+2,15));
    done[2]=1;
    assert(!beacon_event(done[1],done+2,16));
    done[2]=0;
    done[3]=2<<16;
    assert(!beacon_event(done[1],done+2,16));
    beacon.stage=1;
    report.stage=4;
    for (u32 n=26;n<=29;n++) if (n!=27)
        assert(positron(0,REPORT,n,(void *)c,128)==-1);
    clear_receive();
    assert(!m[0] && !r[0] && !done[0] && c[0]==0x11010d);
}
