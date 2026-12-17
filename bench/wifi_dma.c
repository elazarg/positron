/* The driver under trial. Only the test USB controller keeps its
 * previous unrestricted DMA. Translation stays on across trial exit.
 * No exit hook runs at rollback, so the record is all a successor gets. */
#include "wifi_edu.h"

static volatile u64 *device;
static u64 destination;
static struct {
    u32 stage, allowed, guard, fault, source, reason, write, page, enabled;
} report;

static void experiment(struct service *api) {
    report.stage=1;
    volatile u64 *ctl;
    u64 start=locate(api,&ctl);
    if (!start || (ctl[3]&1)) return;
    u32 cmd=api->config(0x304)&65535;
    report.stage=3;
    if (!(vtd[2]&1024) || !(vtd[4]&64) || (vtd[7]&(TE|0x06000000)) ||
        vtd[0x34/4] || (vtd[2]>>24)!=0x22) return;

    /* Root, contexts, four page-table levels, data and a sentinel.
     * Use identity IOVAs so the sentinel WOULD change without isolation. */
    volatile u64 (*p)[512]=(void *)start;
    for (u32 i=0; i<=TABLES; i++)
        for (u32 j=0; j<512; j++) p[i][j]=0;
    p[0][0]=(u64)p[1]|1;
    p[1][XHCI*2]=9;
    p[1][XHCI*2+1]=0x102;
    p[1][EDU*2]=(u64)p[2]|1;
    p[1][EDU*2+1]=0x202;
    u64 data=(u64)p[6], guard=(u64)p[7];
    for (u32 i=0; i<4; i++)
        p[2+i][(data>>(39-9*i))&511]=(u64)p[3+i]|3;
    p[6][0]=value;
    p[7][0]=~value;
    *(volatile struct owner *)p[TABLES]=(struct owner){MAGIC,start,data,(u64)ctl,EDU,HELD};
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
