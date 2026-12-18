/* SEC_RT paging data from the hash-checked file. The first 664 bytes
 * are the CSS record. The second record spans 59 whole pages but its
 * source starts 1,888 bytes into a page. Align it for read-only DMA and
 * undo the move after a confirmed stop. The dashboard starts at 440. */
enum { CSS=15, SAVE=435-48, PAD=436-48, DATA=16+272, GAP=1888, PAGES=59 };
_Static_assert(272*4096+GAP==1116000 && 1116000+PAGES*4096==1357664 &&
               16*4096+IMAGE<=SAVE*4096 && PAD+48<440,"paging layout");
static struct {
    u32 stage, mapped, flags, before, after, header, length, faults, elapsed_us, restored;
} paging;

/* A disjoint range in the same leaf as the ring. Page zero of this
 * range is CSS. Map the five unused tail pages to one zero page. */
static u32 first_page(void) { return (bus(0)>>12&511)==16 ? 111 : 319; }
static int map_cache(void) {
    u32 start=first_page();
    for (u32 i=0;i<=64;i++) if (p[6][start+i]) return 0;
    volatile u8 *aligned=(void *)p[DATA], *css=(void *)p[CSS], *saved=(void *)p[SAVE];
    for (u32 i=0;i<4096;i++) css[i]=i<664 ? fw[1115324+i] : 0;
    for (u32 i=0;i<GAP;i++) saved[i]=aligned[i];
    for (u32 i=0;i<PAGES*4096;i++) aligned[i]=aligned[i+GAP];
    for (u32 i=0;i<512;i++) p[PAD][i]=0;
    sync(css,4096);
    sync(aligned,PAGES*4096);
    sync(p[PAD],4096);
    p[6][start]=(u64)p[CSS]|1;
    for (u32 i=0;i<64;i++)
        p[6][start+1+i]=(u64)p[i<PAGES ? DATA+i : PAD]|1;
    sync(p[6],4096);
    paging.mapped=1;
    return 1;
}
static void restore_cache(void) {
    volatile u8 *aligned=(void *)p[DATA], *saved=(void *)p[SAVE];
    for (u32 i=PAGES*4096;i>0;i--) aligned[i-1+GAP]=aligned[i-1];
    for (u32 i=0;i<GAP;i++) aligned[i]=saved[i];
}

static void page_descriptor(void) {
    volatile u32 *c=(void *)p[EXTRA+CMD], *d=(void *)p[EXTRA+TFD];
    for (u32 i=0;i<38;i++) c[i]=0;
    c[0]=0x14f;
    c[1]=144;
    c[2]=paging.flags=0x303; /* secured, enabled, three pages in final block */
    c[3]=15;
    c[4]=8;
    u32 first=(bus(0)>>21<<9)+first_page();
    c[5]=first;
    for (u32 i=0;i<8;i++) c[6+i]=first+1+8*i;
    d[0]=1u<<24;
    d[1]=(u32)bus(CMD);
    d[2]=(bus(CMD)>>32)|(152u<<4);
    sync(c,152);
    sync(d,128);
}
static void page_command(void) {
    paging.stage=1;
    volatile u32 *alive=(void *)p[11], *used=(void *)p[10];
    paging.before=p[10][256]&0xfff;
    if (report.at!=8 || paging.before!=1 || (used[0]&0xfff)!=1 ||
        vtd[7]>>30!=3 || vtd[0x34/4] || (csr[GP]&0x08000019)!=0x08000009 ||
        (alive[0]&0x3fff)!=72 || alive[1]!=0xc0000001 || alive[2]!=0xcafe ||
        alive[3]!=46 || alive[4]!=0x7e3e4b69 || alive[7]!=0x813a30 ||
        alive[12]!=0x817080 || alive[17]!=0x8800c4 || prph(0xa02c00)!=0x817080) return;
    for (u32 i=0;i<COUNT;i++) if (p[6][(bus(i)>>12)&511]!=mapping(i)) return;
    if (!map_cache()) return;
    page_descriptor();
#include "wifi_scheduler.h"
    paging.stage=2;
    wait_ticks(5*tick);
    if ((p[10][256]&0xfff)!=1 || vtd[0x34/4]) return;
    u64 start=ticks();
    paging.stage=3;
    csr[0x460/4]=1;
    do {
        paging.after=p[10][256]&0xfff;
        paging.faults=vtd[0x34/4];
    } while (paging.after==1 && !paging.faults && ticks()-start<200*tick);
    paging.elapsed_us=(ticks()-start)*1000/tick;
    if (paging.after<2 || paging.after>8 || paging.faults || (used[1]&0xfff)!=2) return;
    volatile u32 *reply=(void *)p[12];
    paging.length=reply[0]&0x3fff;
    paging.header=reply[1];
    if ((paging.header&~0x100u)==0x4f && paging.length>=4 && paging.length<=4092)
        paging.stage=4;
}
