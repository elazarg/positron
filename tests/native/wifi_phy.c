#define POS_VERSION 40
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <string.h>

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static u32 regs[0x2000/4],unit[32];
static u8 log_data[TOTAL];

int main(void) {
    p=pages;
    csr=regs;
    vtd=unit;
    unit[7]=0xc0000000;
    regs[GP]=0x0804000d;
    tick=10000;
    u32 at=0;
    for (int i=10;i>=0;i--) {
        u32 size=i>2 ? 3080 : i==2 ? 12 : 26;
        put(log_data+at,i>2 ? 5 : i==2 ? 4 : i+1);
        put(log_data+at+2,size);
        put(log_data+at+4,i>2 ? i-3 : 0);
        at+=4+size;
    }
    assert(at==TOTAL && index_records(log_data));
    put(log_data+4,6);
    assert(!index_records(log_data)); /* duplicate */
    put(log_data+4,7);
    put(log_data+2,4092);
    assert(!index_records(log_data));
    put(log_data+2,3080);
    assert(index_records(log_data));
    for (u32 j=0;j<8;j++) pages[8][j]=j+1;
    phy.consumed=2;
    for (u32 n=1;n<=13;n++) {
        u32 want=n<<16|(n==1 ? 0x98 : n==13 ? 0x6a : 0x6c);
        assert(phy_descriptor(n)==want);
        u32 *c=(void *)pages[7], *d=(void *)pages[EXTRA+TFD];
        assert(c[0]==(want|0x100) && d[32*n]==1u<<24);
        assert(d[32*n+1]==(u32)(u64)c);
        assert(d[32*n+2]==(((u64)c>>32)|((8+c[1])<<4)));
        if (n==1) assert(c[1]==4 && c[2]==3);
        else if (n==13) assert(c[1]==12 && c[2]==0x330018 && c[3]==0xf0615db && c[4]==0xf02958b);
        else assert(!memcmp(c+2,item[n-2],c[1]));
        u32 i=n+1, slot=i%8;
        u32 *r=(void *)pages[slot<4 ? 11+slot : EXTRA+slot-4];
        r[0]=4;
        r[1]=want|0x100;
        ((u32 *)pages[10])[i]=slot+1;
        pages[10][256]=i+1;
        assert(!phy_receive(want));
    }
    assert(phy.bytes==TOTAL && phy.consumed==15 && regs[0x1c80/4]==16);
    assert(phy_receive(0)==5);
    unit[0x34/4]=1;
    assert(phy_receive(0)==1);
    unit[0x34/4]=0;
    pages[10][256]=16;
    assert(phy_receive(0)==2);
}
