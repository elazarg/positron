/* The record after a refused shutdown. Page 24 only reads. Page 25
 * acknowledges one fault, and only a refused write by the stopped
 * radio to a page it may read. Page 26 shows the command page. Never
 * wake the radio, change translation or reuse a buffer. */
#include "wifi_live.h"

static volatile u64 (*p)[512];
#include "wifi_queues.h"

static struct {
    u32 board, status, faults, root, state, mappings;
    u64 page, record, cmd, tfd, kw;
    u32 closed, id, response[5], writable, cleared, changed, first;
} report;

/* The command page against the one request the trial writes there. */
static void compare(void) {
    static const u32 request[4]={0x0188,8,1u<<16,4u<<16};
    volatile u32 *cmd=(void *)p[EXTRA+CMD];
    for (u32 i=1024;i--;)
        if (cmd[i]!=(i<4 ? request[i] : 0)) { report.changed++; report.first=4*i; }
}
static void examine(void) {
    report.status=vtd[7];
    report.faults=vtd[0x34/4];
    report.page=*(volatile u64 *)faults();
    report.record=*(volatile u64 *)(faults()+2);
    const struct owner *o=(const void *)p[TABLES];
    if (report.status>>30!=3 || *(volatile u64 *)(vtd+8)!=(u64)p ||
        o->magic!=MAGIC || o->root!=(u64)p || o->requester!=WIFI ||
        o->page!=(u64)p[7] || o->device!=(u64)p[8]) return;
    report.root=1;
    report.state=o->state;
    for (u32 j=0;j<COUNT;j++) {
        u64 entry=p[6][(bus(j)>>12)&511];
        report.mappings+=(entry|2)==(mapping(j)|2);
        report.writable|=(u32)(entry>>1&1)<<j;
    }
    if (report.mappings!=COUNT) return;
    report.cmd=bus(CMD);
    report.tfd=bus(TFD);
    report.kw=bus(KW);
    report.closed=p[10][256]&0xfff;
    report.id=p[10][1]&0xfff;
    if (report.closed<3 || report.id!=3) return;
    volatile u32 *r=(void *)p[13];
    for (u32 i=0;i<4;i++) report.response[i]=r[i];
    if ((r[0]&0x3fff)==16 && (r[1]&~0x100u)==0x88 && r[2]==0x40000 && r[3]==1)
        report.response[4]=r[4];
}
/* One pending record and no overflow. The radio's stop was
 * acknowledged, so nothing can add a fault behind this one. */
static void acknowledge(void) {
    if (report.cleared || !report.root || report.state!=STOPPED ||
        report.mappings!=COUNT || report.faults!=2 ||
        report.record!=(0x8000000500000000ull|WIFI)) return;
    for (u32 j=0;j<COUNT;j++)
        if (report.page==bus(j) && !(report.writable>>j&1)) {
            faults()[3]=1u<<31;
            report.cleared=1;
            report.faults=vtd[0x34/4];
        }
}
static void readback(struct service *api) {
    (void)command, (void)flush, (void)sync;
    p=(void *)locate(api,&report.board);
    if (!p || report.board!=1 || !space(api) ||
        *(volatile u64 *)(vtd+2)!=0x00d2008c40660462ull) { p=0; return; }
    compare();
    examine();
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { readback(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (n==26 && p && size>=128) { copy(dst,(const u8 *)p[EXTRA+CMD],128); return 128; }
    if (n<24 || n>25 || size<sizeof(report)) return -1;
    if (n==25) acknowledge();
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
