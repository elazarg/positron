#define POS_VERSION 47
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
    u32 *c=(void *)pages[7], *b=c+2;
    const u32 ids[]={8,0x28,0x2b,0x2b,0x28,8}, sizes[]={40,148,24,24,148,40};
    for (u32 i=0;i<6;i++) {
        memset(c,0xff,4096);
        u32 h=((16+i)<<16)|ids[i];
        assert(phy_descriptor(16+i)==h);
        assert(c[0]==(h|0x100) && c[1]==sizes[i] && !b[0] && b[1]==(i<3 ? 1u : 3u));
        if (i==0 || i==5) {
            assert(!b[2] && !b[3] && b[4]==1 && b[5]==1);
            assert(b[6]==3 && b[7]==0x2806 && !b[8] && !b[9]);
        } else if (i==1) {
            assert(b[2]==5 && !b[3] && (b[4]&255)==2 && b[5]<=0xffff);
            assert(b[6]==0xffffffff && b[7]==0xffff && b[8]==15 && b[9]==21);
            assert(!b[10] && !b[11] && !b[12] && b[13]==0x44 && !b[14]);
            for (u32 j=0;j<4;j++) {
                assert(b[15+2*j]==0x03ff000f && b[16+2*j]==(3|(256u<<j)));
            }
            for (u32 j=23;j<37;j++) assert(b[j]==(j==33));
        } else if (i==4) {
            for (u32 j=2;j<37;j++) assert(!b[j]);
        } else {
            assert(b[2]==(i==2 ? 0 : 0xffffffffu));
            assert(b[3]==0xffffffff && b[4]==0xffffffff && !b[5]);
        }
        assert(b[sizes[i]/4]==0xffffffff);
    }

    u32 data[4+51]={1,0x07003030,0,51,0x34b};
    assert(profile_reply(data,sizeof(data)));
    assert(profile.channel_1==0x34b);
    profile.stage=3;
    profile.channel_1^=8;
    station_cycle();
    assert(station.stage==1 && !station.sent && !regs[0x460/4]);
    profile.channel_1^=8;
    regs[GP]=0;
    station_cycle();
    assert(station.error==1 && !station.sent && !regs[0x460/4]);
    regs[GP]=0x0804000d;
    u32 *r=(void *)pages[11];
    r[0]=8;
    r[1]=0x12012b;
    r[2]=1;
    ((u32 *)pages[10])[0]=1;
    pages[10][256]=1;
    assert(phy_receive(0x12002b)==8 && !station.bound);
    r[2]=0;
    r[0]=4;
    assert(phy_receive(0x12002b)==8 && !station.bound);
    r[0]=8;
    assert(phy_receive(0x13002b)==4 && !station.unbound);
    assert(!phy_receive(0x12002b) && station.bound);
    phy.consumed=0;
    r[1]=0x13012b;
    assert(!phy_receive(0x13002b) && station.unbound);

    memset(&station,0,sizeof(station));
    phy.consumed=0;
    for (u32 i=0;i<6;i++) {
        r=(void *)pages[i<4 ? 11+i : EXTRA+i-4];
        r[0]=ids[i]==0x2b ? 8 : 4;
        r[1]=((16+i)<<16)|ids[i];
        r[2]=0;
        ((u32 *)pages[10])[i]=i+1;
    }
    pages[10][256]=6;
    station_cycle();
    assert(station.stage==3 && station.bound && station.unbound && !station.faults);
    assert(station.sent==6 && station.replies==6 && regs[0x460/4]==22);
    assert(positron(0,REPORT,34,(void *)c,128)==48 && c[0]==3);
    for (u32 n=26;n<=29;n++) if (n!=27)
        assert(positron(0,REPORT,n,(void *)c,128)==-1);
    clear_receive();
    assert(!r[1] && !pages[11][0] && c[0]==3);
}
