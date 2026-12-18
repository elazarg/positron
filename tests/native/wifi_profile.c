#define POS_VERSION 41
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <string.h>

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static u32 regs[0x2000/4],unit[32];

int main(void) {
    p=pages;
    csr=regs;
    vtd=unit;
    unit[7]=0xc0000000;
    regs[GP]=0x0804000d;
    tick=10000;
    u32 *c=(void *)pages[7];
    memset(c,0xff,4096);
    assert(phy_descriptor(14)==0xe009b);
    assert(c[0]==0xe019b && c[1]==8 && c[2]==1 && c[3]==0x15);
    assert(phy_descriptor(15)==0xf00c8);
    assert(c[0]==0xf01c8 && c[1]==28 && c[2]==0x105a5a);
    for (u32 i=3;i<9;i++) assert(!c[i]);

    u32 data[4+51]={0,0x07003030,0,51};
    assert(!profile_reply(data,15));
    assert(!profile_reply(data,sizeof(data)-1));
    data[3]=0x40000033;
    assert(!profile_reply(data,sizeof(data)));
    data[3]=51;
    data[0]=2;
    assert(!profile_reply(data,sizeof(data)));
    data[0]=1;
    data[4]=1;
    data[17]=1;
    data[18]=0x121;
    data[19]=0xffffffff;
    /* The coexistence ACK closes the second batch. The next reply can
     * share a buffer with an unsolicited notification. */
    u32 *r=(void *)pages[EXTRA+3];
    r[0]=4;
    r[1]=0xe009b;
    ((u32 *)pages[10])[15]=8;
    pages[10][256]=16;
    phy.consumed=15;
    assert(!phy_receive(0xe009b) && regs[0x1c80/4]==24);
    r=(void *)pages[11];
    r[0]=4;
    r[1]=0x800000fe;
    r[16]=4+sizeof(data);
    r[17]=0xf01c8;
    memcpy(r+18,data,sizeof(data));
    ((u32 *)pages[10])[16]=1;
    pages[10][256]=17;
    assert(!phy_receive(0xf00c8) && phy.events==1);
    assert(profile.country==0x3030 && profile.source==7 && profile.status==1);
    assert(profile.channel_36==0x121 && profile.valid_24==0x2001);
    phy.consumed=16;
    r[16]--;
    assert(phy_receive(0xf00c8)==6);
    assert(phy_receive(0xe009b)==4);
}
