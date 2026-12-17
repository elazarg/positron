/* Disposable Q35 guest ONLY. EDU stands in for the 00:14.3 requester.
 * Only the test USB controller keeps its previous unrestricted DMA.
 * Translation stays on across trial exit until the VM is destroyed. */
#include "touch/pad.h"

enum { XHCI=0xa0, EDU=0xa3, TE=1u<<31, ROOT=1u<<30, WAIT=1200 };
static volatile u32 *const vtd=(void *)0xfed90000ull;
static volatile u64 *device;
static u64 destination;
static struct {
    u32 stage, allowed, guard, fault, source, reason, write, page, enabled;
} report;

static int wait(volatile u32 *reg,u32 mask,u32 expected,u64 timeout) {
    u64 then=ticks();
    do {
        if ((*reg&mask)==expected) return 0;
        __asm__ volatile("pause");
    } while (ticks()-then<timeout);
    return -1;
}
static int dma(volatile u64 *ctl,u64 src,u64 dst,u32 cmd,u64 timeout) {
    if (ctl[3]&1) return -1;
    ctl[0]=src;
    ctl[1]=dst;
    ctl[2]=8;
    ctl[3]=cmd;
    return wait((volatile u32 *)&ctl[3],1,0,timeout);
}

static void experiment(struct service *api) {
    report.stage=1;
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220 ||
        api->config(0)!=0x000d1b36 || api->config(0x300)!=0x11e81234) return;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2f9000+64*4096 ||
        *(volatile u32 *)(base+0x2e7064)>48 || !api->clock || api->clock>10000000) return;
    report.stage=2;
    u32 bar=api->config(0x310), cmd=api->config(0x304)&65535;
    if (!(cmd&2) || (bar&0xfffff) || bar<0x10000000 || bar>=0xfec00000) return;
    volatile u64 *ctl=(void *)((u64)bar+0x80);
    if (*(volatile u32 *)(u64)bar!=0x010000edu || (ctl[3]&1)) return;
    report.stage=3;
    if (!(vtd[2]&1024) || !(vtd[4]&64) || (vtd[7]&(TE|0x06000000)) ||
        vtd[0x34/4] || (vtd[2]>>24)!=0x22) return;

    /* Root, contexts, four page-table levels, data and a sentinel.
     * Use identity IOVAs so the sentinel WOULD change without isolation. */
    u64 start=base+0x2f9000+48*4096;
    if ((start&4095) || start+8*4096>0x10000000) return;
    volatile u64 (*p)[512]=(void *)start;
    for (u32 i=0; i<8; i++)
        for (u32 j=0; j<512; j++) p[i][j]=0;
    p[0][0]=(u64)p[1]|1;
    p[1][XHCI*2]=9;
    p[1][XHCI*2+1]=0x102;
    p[1][EDU*2]=(u64)p[2]|1;
    p[1][EDU*2+1]=0x202;
    u64 data=(u64)p[6], guard=(u64)p[7];
    for (u32 i=0; i<4; i++)
        p[2+i][(data>>(39-9*i))&511]=(u64)p[3+i]|3;
    u64 value=0xa37012345a5a1234ull;
    p[6][0]=value;
    p[7][0]=~value;
    __asm__ volatile("mfence" ::: "memory");
    u64 timeout=WAIT*api->clock;
    report.stage=4;
    *(volatile u64 *)(vtd+8)=start;
    vtd[6]=ROOT;
    if (wait(vtd+7,ROOT,ROOT,timeout)) return;
    vtd[6]=TE;
    if (wait(vtd+7,TE,TE,timeout)) return;

    report.stage=5;
    if (api->config(0x304)%65536!=cmd) return;
    __asm__ volatile("outw %%ax,%%dx" :: "d"(0xcfc), "a"(cmd|4) : "memory");
    if (!(api->config(0x304)&4)) return;
    if (dma(ctl,data,0x40000,1,timeout) ||
        dma(ctl,0x40000,data+8,3,timeout) || vtd[0x34/4]) return;
    report.allowed=p[6][1]==value;
    report.stage=6;
    if (dma(ctl,0x40000,guard,3,timeout)) return;
    report.guard=p[7][0]==~value;
    report.fault=vtd[0x34/4];
    u64 record=*(volatile u64 *)(vtd+0x228/4);
    report.source=record&65535;
    report.reason=(record>>32)&255;
    report.write=record>>62==2;
    report.page=*(volatile u64 *)(vtd+0x220/4)==guard;
    device=ctl;
    destination=data+16;
    report.stage=7;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) { experiment(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,16); put(dst+2,0); return 4; }
    if (page!=24 || n<sizeof(report)) return -1;
    if (report.stage>=5) report.enabled=vtd[7]>>31;
    copy(dst,(const u8 *)&report,sizeof(report));
    /* Leave a legal write in flight while the host rolls back. No page
     * is recycled. QMP observes the destination independently. */
    if (report.stage==7 && report.allowed && report.guard && report.enabled) {
        device[0]=0x40000;
        device[1]=destination;
        device[2]=8;
        device[3]=3;
    }
    return sizeof(report);
}
