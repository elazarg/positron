#define POS_VERSION 31
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <string.h>

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static u32 regs[0x2000/4],unit[32];

int main(void) {
    static const u8 request[]={0x88,1,0,0,8,0,0,0,0,0,1,0,0,0,4,0};
    u8 out[128];
    p=pages;
    csr=regs;
    vtd=unit;
    tick=1000;
    report.stage=4;
    report.at=9;
    unit[7]=0xc0000000;
    regs[GP]=9;
    regs[0x450/4]=0x817080;
    pages[10][0]=1ull|(2ull<<32);
    pages[10][256]=2;
    u32 alive[13]={72,0xc0000001,0xcafe,46,0x7e3e4b69,[12]=0x817080};
    memcpy(pages[11],alive,sizeof(alive));
    for (u32 j=0;j<COUNT;j++) {
        u32 i=(bus(j)>>12)&511;
        assert(i==480+j);
        assert((mapping(j)&4095)==(j<=CMD ? 3 : 1));
        pages[6][i]=mapping(j);
    }
    assert(admissible());
    unit[0x34/4]=2;
    assert(!admissible());
    unit[0x34/4]=0;
    /* The radio must be able to write back into the command page. */
    pages[6][480+CMD]&=~2ull;
    assert(!admissible());
    pages[6][480+CMD]|=2;
    pages[6][480+TFD]|=2;
    assert(!admissible());
    pages[6][480+TFD]&=~2ull;
    pages[10][256]=3;
    assert(!admissible());
    pages[10][256]=2;
    pages[11][1]^=1;
    assert(positron(0,REPORT,30,out,sizeof(out))==84 && tx.stage==1);
    assert(!pages[EXTRA+CMD][0]);
    pages[11][1]^=1;
    for (u32 kick=0;kick<2;kick++) {
        memset(&tx,0,sizeof(tx));
        assert(positron(0,REPORT,31-kick,out,sizeof(out))==84);
        assert(tx.stage==3 && tx.sent==kick && tx.after==2 && tx.elapsed_us>=200000);
        assert(regs[0x460/4]==kick);
        assert(!memcmp(pages[EXTRA+CMD],request,sizeof(request)));
        assert(pages[EXTRA+TFD][0]==(bus(CMD)<<32 | 1u<<24));
        assert(pages[EXTRA+TFD][1]==((bus(CMD)>>32) | 16u<<4));
        /* Re-reading either page cannot submit, even after a timeout. */
        regs[0x460/4]=42;
        assert(positron(0,REPORT,30,out,sizeof(out))==84);
        assert(regs[0x460/4]==42);
    }
    regs[RESET]=0x100;
    assert(positron(0,REPORT,27,out,sizeof(out))==128 && report.stage==5);
    return 0;
}
