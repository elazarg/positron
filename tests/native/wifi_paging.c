#define POS_VERSION 38
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static u64 pages[EXTRA+COUNT+256][512] __attribute__((aligned(2097152)));
static u8 image[IMAGE];
static u32 regs[0x2000/4],unit[32];

int main(int argc,char **argv) {
    if (argc==2) {
        FILE *file=fopen(argv[1],"rb");
        assert(file && fread(image,1,IMAGE,file)==IMAGE);
        fclose(file);
    } else for (u32 i=0;i<IMAGE;i++) image[i]=(i*17+i/23)&255;
    for (u32 half=0;half<2;half++) {
        memset(pages,0,sizeof(pages));
        memset(regs,0,sizeof(regs));
        memset(&paging,0,sizeof(paging));
        p=pages+half*256;
        csr=regs;
        vtd=unit;
        fw=(const u8 *)p[16];
        memcpy((void *)fw,image,IMAGE);
        u32 start=first_page();
        assert(start==(half ? 111 : 319));
        for (u32 j=7;j<=14;j++) p[6][((u64)p[j]>>12)&511]=(u64)p[j]|3;
        for (u32 j=0;j<COUNT;j++) p[6][(bus(j)>>12)&511]=mapping(j);
        p[6][start+64]=1;
        assert(!map_cache() && !memcmp(fw,image,IMAGE));
        p[6][start+64]=0;
        assert(map_cache());
        assert(!memcmp((void *)p[CSS],image+1115324,664));
        assert(!memcmp((void *)p[DATA],image+1116000,241664));
        assert(p[6][start]==((u64)p[CSS]|1));
        for (u32 i=0;i<64;i++)
            assert(p[6][start+1+i]==((u64)p[i<PAGES ? DATA+i : PAD]|1));
        page_descriptor();
        volatile u32 *c=(void *)p[EXTRA+CMD], *d=(void *)p[EXTRA+TFD];
        assert(c[0]==0x14f && c[1]==144 && c[2]==0x303 && c[3]==15 && c[4]==8);
        assert((c[5]&511)==start);
        for (u32 i=0;i<8;i++) assert(c[6+i]==c[5]+1+8*i);
        for (u32 i=14;i<38;i++) assert(!c[i]);
        assert(d[0]==1u<<24 && d[1]==(u32)bus(CMD) && d[2]==((bus(CMD)>>32)|(152u<<4)));
        restore_cache();
        assert(!memcmp(fw,image,IMAGE));
        report.stage=4;
        u8 out[128];
        assert(positron(0,REPORT,30,out,sizeof(out))==sizeof(paging));
        assert(paging.stage==1 && !regs[0x460/4]);
        regs[0x460/4]=99;
        positron(0,REPORT,30,out,sizeof(out));
        assert(regs[0x460/4]==99);
    }
}
