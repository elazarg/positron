/* Turn DMA translation on for the unit the radio shares. Every other
 * requester keeps unrestricted access. The radio gets one page. The
 * radio itself is left alone. Translation stays on across trial exit
 * unless the host asks for it to be turned off again. */
#include "wifi_live.h"

static struct {
    u32 stage, board, version, status, fault, control, protect, enabled, faults, off;
    u64 cap, ecap;
} report;
static struct owner *own;
static u64 rate;

static void guard(struct service *api) {
    report.stage=1;
    u64 start=locate(api,&report.board);
    if (!start) return;
    report.stage=2;
    report.version=vtd[0];
    report.cap=*(volatile u64 *)(vtd+2);
    report.ecap=*(volatile u64 *)(vtd+4);
    report.status=vtd[7];
    report.fault=vtd[0x34/4];
    report.control=vtd[0x38/4];
    report.protect=vtd[0x64/4];
    /* Four-level tables and pass-through. One fault record. No write
     * buffer or caching mode. No protected region. Nothing enabled.
     * On the Predator, exactly the unit the survey recorded. */
    if (!(vtd[2]&1024) || !(vtd[4]&64) || (vtd[2]&0x90) || (vtd[3]&0xff00) ||
        (report.status&(TE|0x06000000)) || report.fault || (report.protect&0x80000001) ||
        faults()-vtd>1020 || iotlb()-vtd>1020 ||
        (report.board==1 && (report.version!=16 || report.cap!=0x00d2008c40660462ull ||
                             report.ecap!=0xf050daull))) return;
    report.stage=3;
    vtd[0x38/4]=1u<<31; /* no fault interrupt */

    /* Root, two context tables, four page-table levels, data and a
     * guard page. Every requester on every bus passes through one shared
     * table. Only bus zero differs, and there only the radio's entry. */
    volatile u64 (*p)[512]=(void *)start;
    for (u32 i=0; i<=TABLES; i++)
        for (u32 j=0; j<512; j++) p[i][j]=0;
    for (u32 i=0; i<256; i++) {
        p[0][i*2]=(u64)p[i ? 1 : 2]|1;
        p[1][i*2]=p[2][i*2]=9;
        p[1][i*2+1]=p[2][i*2+1]=0x102;
    }
    p[2][WIFI*2]=(u64)p[3]|1;
    p[2][WIFI*2+1]=0x202;
    u64 data=(u64)p[7];
    for (u32 i=0; i<4; i++)
        p[3+i][(data>>(39-9*i))&511]=(u64)p[4+i]|3;
    own=(void *)p[TABLES];
    *own=(struct owner){MAGIC,start,data,0,WIFI,HELD};
    sync(p,(TABLES+1)*4096);
    report.stage=4;
    *(volatile u64 *)(vtd+8)=start;
    if (command(ROOT,ROOT,rate)) return;
    /* Hardware may hold entries cached before the new root. */
    *(volatile u64 *)(vtd+10)=1ull<<63|1ull<<61;
    if (wait(vtd+11,1u<<31,0,rate) || !(vtd[11]&0x18000000) || flush(rate) ||
        command(TE,TE,rate)) return;
    report.stage=5;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) { rate=WAIT*api->clock; guard(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,20); put(dst+2,0); return 4; }
    if (page<24 || page>25 || n<sizeof(report)) return -1;
    /* The host may end the experiment with the unit as it found it. */
    if (page==25 && report.stage==5) {
        own->magic=0;
        report.off=!command(TE,0,rate);
        report.stage=6;
    }
    if (report.stage>=5) {
        report.enabled=vtd[7]>>31;
        report.faults=vtd[0x34/4];
    }
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
