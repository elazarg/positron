#define POS_VERSION 35
#include "../../bench/wifi_load.c"
#include <assert.h>

int main(void) {
    static u64 pages[15][512];
    static u32 regs[0x2000/4];
    static u8 image[IMAGE], out[128];
    const u32 masks[]={1,3,7,15,0x1ffff,0x3ffff,0x7ffff,0xfffff};
    for (u32 i=0;i<8;i++) {
        assert(runtime_status(i)==masks[i]);
        assert(section[i][0]+section[i][2]<=IMAGE);
    }
    p=pages;
    csr=regs;
    tick=1000;
    fw=image;
    image[1059076+13*4096]=123;
    report.stage=2;
    assert(positron(0,REPORT,25,out,sizeof(out))==128);
    assert(report.stage==4 && report.at==8);
    assert(regs[0x1af0/4]==~0u && regs[0x19c8/4]==0x80455000);
    assert((regs[0x194c/4]&0xffff)==2960 && ((u8 *)pages[7])[0]==123);
    regs[0x1af0/4]=0;
    positron(0,REPORT,25,out,sizeof(out));
    assert(!regs[0x1af0/4]);
    regs[RESET]=0x100;
    positron(0,REPORT,27,out,sizeof(out));
    assert(report.stage==5 && ((struct owner *)p[TABLES])->state==STOPPED);
}
