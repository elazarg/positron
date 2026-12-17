/* End one cycle on the exact unit and record the guard installed.
 * A cancelled bank, an absent reply or a reset request alone cannot
 * vouch for the firmware's DMA stop. Leave unknown records intact. */
#include "wifi_live.h"
#include "wifi_radio.h"

static struct {
    u32 stage, step, off, hw, gp, status, reset, flags, unused[24];
} report;
static struct owner *own;

/* 2: no radio in QEMU. 3: a single loader page, possibly retired,
 * requiring a fresh stop. 4: acknowledged firmware stop and reset. */
static u32 identify(volatile u64 (*p)[512],u32 board) {
    own=(void *)p[TABLES];
    if ((vtd[7]&(TE|ROOT|0x06000000))!=(u32)(TE|ROOT) ||
        *(volatile u64 *)(vtd+8)!=(u64)p ||
        own->magic!=MAGIC || own->root!=(u64)p || own->page!=(u64)p[7]) return 1;
    if (board==2) return adopt(own,p) ? 2 : 1;
    if (own->state==STOPPED && own->device==(u64)p[8] && own->requester==WIFI)
        return 4;
    if (own->state!=HELD || own->device) return 1;
    if (!own->requester && !p[6][(own->page>>12)&511]) return 3;
    return adopt(own,p) ? 3 : 1;
}

static void start(struct service *api) {
    u32 board=0;
    volatile u64 (*p)[512]=(void *)locate(api,&board);
    if (!p) return;
    tick=api->clock;
    report.status=vtd[7];
    report.gp=vtd[0x34/4];
    report.stage=identify(p,board);
    if (report.stage==3 && radio(api)) report.stage=1;
    /* Preserve any unrelated fault for its owner. Only the retired
     * loader's deliberately denied read may be cleared. */
    if (report.gp && (report.stage!=3 || own->requester ||
        (report.gp&~3u) || !(report.gp&2) || (u16)faults()[2]!=WIFI ||
        *(volatile u64 *)faults()!=own->page || faults()[3]>>30!=3 ||
        (u8)faults()[3]!=6)) report.stage=1;
    (void)wake, (void)begin, (void)sync;
}

static void finish(void) {
    report.off=1;
    if (report.stage==3 && quiet()) { report.step=1; return; }
    if (flush(WAIT*tick)) { report.step=2; return; }
    if (command(TE,0,WAIT*tick)) { report.step=3; return; }
    own->magic=0;
    faults()[3]=1u<<31;
    vtd[0x34/4]=1;
    report.off=2;
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,28); put(dst+2,0); return 4; }
    if ((n!=24 && n!=26) || size<sizeof(report)) return -1;
    if (n==26 && report.stage>=2 && !report.off) finish();
    if (report.stage) report.flags=vtd[7]>>31<<3;
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
