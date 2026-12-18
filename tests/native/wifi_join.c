#define POS_VERSION 60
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
    assert(!invited());
    u8 sample[40]={1,0,0,0,2,0,0,0,0,1,2,0,0,0,0,2};
    memcpy(sample+16,"DIRECT-abc12345-POSITRON",24);
    memcpy((void *)invitation,sample,sizeof(sample));
    assert(invited());
    for (int i=0;i<40;i++) if (i==0 || i==2 || i==4 || i==10 || i>=16) {
        invitation[i]=0;
        if (i==2) invitation[i]=1;
        assert(!invited());
        invitation[i]=sample[i];
    }
    assert(invited());
    for (u32 i=0;i<9;i++) {
        u32 op[]={0x500,8,0x28,0x9f,0x2b,0x18,0x1d,0x18,0x29};
        u32 size[]={4,40,148,44,24,48,12,48,36};
        u32 *c=(void *)p[7];
        memset(c,255,4096);
        assert(phy_descriptor(i+16)==(((16+i)<<16)|op[i]));
        assert(c[1]==size[i]);
        if (i==2) {
            assert(!memcmp(c+6,local,6));
            assert(!memcmp(c+8,owner,6));
            assert(c[31]==100);
        }
        if (i==3) {
            assert(c[4]==40);
            for (int j=2;j<13;j++) if (j!=4) assert(!c[j]);
        }
        if (i==5 || i==7) assert(!memcmp(c+4,owner,6));
        if (i==6) assert(c[2]==0x05080000 && c[3]==0x40030001);
        if (i==7) assert(c[6]==0x8000 && c[12]==32);
    }
    u32 event[6]={0,0,7,0,0,0};
    assert(!join_reply(0x180029,event,12));
    event[0]=2;
    assert(!join_reply(0x180029,event,16));
    event[0]=0;
    assert(join_reply(0x180029,event,16));
    assert(link_test.event==1 && !link_test.started);
    event[4]=1;
    assert(join_notice(0x8000012a,event,24) && !link_test.started);
    event[5]=1;
    assert(join_notice(0x8000012a,event,24) && link_test.started);
    event[2]=8;
    assert(!join_notice(0x8000012a,event,24));
    u32 rx[64]={0};
    u8 *m=(u8 *)(rx+12);
    rx[3]=3; rx[8]=1<<16;
    m[0]=0x80;
    memset(m+4,255,6);
    memcpy(m+10,owner,6);
    memcpy(m+16,owner,6);
    m[32]=100; m[34]=17;
    m[37]=24; memcpy(m+38,network,24);
    m[62]=3; m[63]=1; m[64]=1;
    memcpy(m+65,rsn_ie,22);
    for (u32 n=36;n<87;n++) assert(!group_beacon(m,n));
    assert(group_beacon(m,87));
    for (u32 i=0;i<4;i++) {
        u32 offset=(u32[]){38,64,75,84}[i];
        m[offset]^=1;
        assert(!group_beacon(m,87));
        m[offset]^=1;
    }
    rx[0]=87;
    station_receive(rx,48+86);
    assert(!link_test.matched);
    station_receive(rx,48+87);
    assert(link_test.matched);
    for (u32 step=1;step<=2;step++) {
        join_descriptor(step);
        u32 *c=(u32 *)p[EXTRA+CMD]+256+64*(step-1);
        u8 *hdr=(void *)(c+15);
        assert(c[0]==0x0500001c+(step-1)*65536);
        assert((c[1]&65535)==(step==1 ? 30u : 86u) && c[2]==0x3808 && c[4]==0x800d);
        u8 *bc=(u8 *)p[EXTRA+CMD]+5*640+2*(step-1);
        assert(c[1]>>16==0xc00);
        assert(word(bc)==(step==1 ? 10u : 24u) && word(bc+512)==word(bc));
        assert(c[12]==(u32)(bus(CMD)+1024+256*(step-1)+12));
        assert((c[13]&0xffffff00)==(0x080f3c00|(bus(CMD)>>32&0xffffff00)));
        assert(hdr[0]==(step==1 ? 0xb0 : 0) && !hdr[1]);
        assert(!memcmp(hdr+4,owner,6) && !memcmp(hdr+10,local,6));
        assert(!memcmp(hdr+16,owner,6));
        if (step==1) assert(word(hdr+26)==1 && !word(hdr+28));
        else assert(!memcmp(hdr+30,network,24) && !memcmp(hdr+64,rsn_ie,22));
        u8 *d=(u8 *)p[EXTRA+TFD+1]+128*(step-1);
        assert(d[3]==3);
        /* The host test can have a virtual address above 36 bits. */
        u64 addr=bus(CMD)+1024+256*(step-1);
        for (u32 i=0;i<3;i++) {
            u32 bytes=(u32[]){20,64,(c[1]&65535)-24}[i];
            u8 *tb=d+4+6*i;
            assert(word(tb)==(addr&65535) && word(tb+2)==((addr>>16)&65535));
            assert(word(tb+4)==(u16)((bytes<<4)|(addr>>32)));
            addr+=bytes;
        }
    }
    memset(m,0,96);
    rx[0]=30;
    link_test.tx=1;
    u32 status[11]={1};
    status[9]=1;
    assert(!join_notice(0x501001c,status,44));
    assert(!join_notice(0x500001c,status,40));
    assert(join_notice(0x500001c,status,44) && link_test.tx_status==1);
    assert(!join_notice(0x500001c,status,44));
    memcpy(m+4,local,6); memcpy(m+10,owner,6); memcpy(m+16,owner,6);
    m[0]=0xb0; m[26]=2;
    m[4]^=2; station_receive(rx,78); assert(!link_test.auth);
    m[4]^=2; station_receive(rx,78); assert(link_test.auth==1);
    link_test.tx=2; m[0]=0x10; m[26]=0; m[28]=1; m[29]=0xc0;
    station_receive(rx,78);
    assert(link_test.assoc==1 && link_test.aid==1);
    link_test.stage=1;
    for (u32 n=26;n<=29;n++) if (n!=27)
        assert(positron(0,REPORT,n,(void *)rx,128)==-1);
}
