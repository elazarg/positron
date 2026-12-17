/* Prepare the Predator's radio to receive. It adopts the record, lets
 * the radio reach six more pages, wakes it and describes a receive
 * ring of eight buffers. The radio stays awake for the program that
 * loads its firmware. No other program may adopt the record now. */
#include "wifi_live.h"
#include "wifi_radio.h"

static struct { u32 stage, step, hw, gp, dma, active, general, faults, enabled; } report;
static volatile u64 (*p)[512];
static struct owner *own;

static u32 prph(u32 at) { csr[0x448/4]=(at&0xfffff)|3u<<24; return csr[0x450/4]; }
static void poke(u32 at,u32 v) { csr[0x444/4]=(at&0xfffff)|3u<<24; csr[0x44c/4]=v; }

#if POS_VERSION == 30
#include "wifi_queues.h"
#endif
static void start(struct service *api) {
    u32 board=0;
    p=(void *)locate(api,&board);
    if (!p || board!=1 || vtd[7]>>30!=3 || vtd[0x34/4]) return;
#if POS_VERSION == 30
    if (!space(api)) return;
#endif
    own=(void *)p[TABLES];
    tick=api->clock;
    (void)flush, (void)command, (void)begin, (void)quiet, (void)faults;
    if (adopt(own,p) && !radio(api)) report.stage=1;
}
/* Page 7 stays the page the loader reads. Page 8 lists the buffers.
 * Page 10 takes the used list and, halfway, the status. Pages 11 to 14
 * are the buffers, each listed twice. Adding an entry needs no flush
 * on this unit. */
static void ring(u32 bare) {
    report.stage=2;
    if (((u64)p[7]^(u64)p[14])>>21) return;
    own->state=QUARANTINED;
    own->device=(u64)p[8];
    for (u32 k=8; k<15; k++) {
        if (k==TABLES) continue;
        for (u32 j=0; j<512; j++) p[k][j]=0;
        p[6][((u64)p[k]>>12)&511]=(u64)p[k]|(k==8 ? 1 : 3);
    }
    for (u32 i=0; i<8; i++) p[8][i]=(u64)p[11+i%4]|(i+1);
#if POS_VERSION == 30
    for (u32 k=0;k<COUNT;k++) {
        for (u32 j=0;j<512;j++) p[EXTRA+k][j]=0;
        p[6][(bus(k)>>12)&511]=mapping(k);
        if (k<4) p[8][4+k]=bus(k)|(5+k);
    }
#endif
    sync(p[6],4096);
    report.stage=3;
    if ((report.step=wake())) return;
#if POS_VERSION == 30
    poke(0xa02c10,0);
    csr[0x197c/4]=bus(KW)>>4;
    csr[0x19d0/4]=bus(TFD)>>8;
#endif
    /* Radio type from the firmware file, then the handshake bits. */
    csr[HW]=(csr[HW]&~0xff0fu)|0x9002;
    csr[0x5c/4]=6;
    u64 list=(u64)p[8], used=(u64)p[10];
    poke(0xa09820,0);
    poke(0xa0980c,0);
    poke(0xa08000,(u32)list);
    poke(0xa08004,list>>32);
    poke(0xa08100,(u32)used);
    poke(0xa08104,used>>32);
    poke(0xa08200,(u32)used+2048);
    poke(0xa08204,used>>32);
    poke(0xa08080,0);
    poke(0xa080c0,0);
    poke(0xa08180,0);
    poke(0xa09820,0x87940000); /* on, 4 KiB buffers, 512 entries */
    poke(0xa09800,3);
    poke(0xa0980c,0x10001);
    csr[0x1c80/4]=8;
    /* The scheduler's mode: 31 queues, activated by the firmware.
     * Without this write the firmware stops with error 0x1044. The
     * bare variant leaves it out to show that. */
    if (!bare) poke(0xa02da8,prph(0xa02da8)|1u<<18|1);
    report.dma=prph(0xa09820);
    report.active=prph(0xa0980c);
    report.general=prph(0xa09808);
    report.stage=4;
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (n<24 || n>26 || size<sizeof(report)) return -1;
    if (n>24 && report.stage==1) ring(n-25);
    if (report.stage) {
        report.hw=csr[HW];
        report.gp=csr[GP];
        report.faults=vtd[0x34/4];
        report.enabled=vtd[7]>>31;
    }
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
