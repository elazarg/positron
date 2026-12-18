#define POS_VERSION 50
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
    for (u32 k=0;k<COUNT;k++) p[6][bus(k)>>12&511]=mapping(k);
    u32 last=bus(COUNT)>>12&511;
    assert(!aux_space());
    p[6][first_page()+64]=(u64)p[PAD]|1;
    p[EXTRA+TFD+1][1]=2;
    assert(!aux_space() && !p[6][last]);
    p[EXTRA+TFD+1][1]=0;
    p[PAD][0]=1;
    assert(!aux_space() && !p[6][last]);
    p[PAD][0]=0;
    p[6][last]=1;
    assert(!aux_space());
    p[6][last]=0;
    assert(aux_space() && p[6][last]==((u64)p[PAD]|1));
    assert(!aux_space());

    u32 *c=(void *)pages[7];
    const u32 ids[]={0x500,0x1d,0x18,0x1d,0x19},sizes[]={4,12,48,12,4};
    const u32 cmd[5][12]={
        {0},{0x01080100,0x40050001,0},
        {0xffff0000,4,0,0,1,0,0,0,0x03000000,0,2,0},
        {0x01080100,0,0},{1}
    };
    const u32 echoes[]={0,0x01080100,1,0x01080100,1};
    for (u32 i=0;i<5;i++) {
        memset(c,0xff,4096);
        u32 h=((16+i)<<16)|ids[i];
        assert(phy_descriptor(16+i)==h);
        assert(c[0]==(h|0x100) && c[1]==sizes[i]);
        assert(!memcmp(c+2,cmd[i],sizes[i]));
        assert(c[2+sizes[i]/4]==0xffffffff);
        u32 *r=(void *)pages[11];
        r[0]=echoes[i] ? 8 : 4;
        r[1]=h|0x100;
        ((u32 *)pages[10])[0]=1;
        pages[10][256]=1;
        phy.consumed=0;
        r[2]=0xffffffff;
        if (i!=4 && echoes[i]) assert(phy_receive(h)==9);
        r[2]=echoes[i];
        r[0]+=4;
        assert(phy_receive(h)==9);
        r[0]-=4;
        assert(!phy_receive(h));
    }
    assert(aux.remove_bytes==4 && aux.remove_word==1);
    assert(aux.added==1 && aux.enable_echo==echoes[1] && aux.disable_echo==echoes[3]);
    assert(!aux_reply(0x120018,(u32[]){2},4));
    assert(!aux_reply(0x120018,(u32[]){1},0));
    assert(!aux_reply(0x13001d,(u32[]){0x01000000},4));
    aux_cycle();
    assert(aux.stage==1 && !aux.sent && !regs[0x460/4]);
    for (u32 n=26;n<=29;n++) if (n!=27)
        assert(positron(0,REPORT,n,(void *)c,128)==-1);
    for (u32 k=TFD+1;k<COUNT;k++)
        for (u32 i=0;i<512;i++) assert(!p[EXTRA+k][i]);
}
