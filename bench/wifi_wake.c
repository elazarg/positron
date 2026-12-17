/* The Predator's radio makes its first transfers, behind translation
 * an earlier program left on. It may read its one page. A read of the
 * next page must be refused. No firmware runs. The radio is reset
 * after each read and before this program returns its report. The
 * host may instead ask for translation to be turned off again. */
#include "wifi_live.h"
#include "wifi_radio.h"

static struct {
    u32 stage, step, off, hw, gp, status, reset, flags;
    u32 first[8], refused[8], again[8];
} report;
static volatile u64 (*p)[512];

/* One read of a whole page by the radio. Records whether it ended, the
 * status registers, the time, what the device RAM then holds and any
 * fault the unit logged. */
static void attempt(u64 bus,u32 *out) {
    volatile u32 *fault=faults();
    fault[3]=1u<<31;
    vtd[0x34/4]=1;
    u64 then=ticks();
    begin(bus);
    out[0]=!wait(csr+FH,1,1,100*tick);
    out[4]=(ticks()-then)*1000/tick;
    out[1]=csr[INTA];
    out[2]=csr[FH];
    out[3]=csr[0x1eb0/4];
    csr[0x40c/4]=SRAM;
    out[5]=csr[0x41c/4];
    out[6]=vtd[0x34/4];
    u64 record=*(volatile u64 *)(fault+2);
    out[7]=(record&65535)|((record>>32)&255)<<16|(u32)(record>>62)<<24|
           (u32)(*(volatile u64 *)fault==bus)<<28;
}

static void start(struct service *api) {
    u32 board=0;
    p=(void *)locate(api,&board);
    if (!p) return;
    tick=api->clock;
    report.stage=1;
    report.status=vtd[7];
    report.gp=vtd[0x34/4];
    if (report.status>>30!=3 || report.gp || !adopt((void *)p[TABLES],p)) return;
    (void)flush, (void)sync; /* this program changes no table */
    report.stage=2;
    if (board==1 && !radio(api)) report.stage=3;
}
/* Allowed, refused, allowed again, from reset each time. The flags
 * record whether the radio confirmed each stop. */
static void probe(void) {
    report.stage=4;
    if ((report.step=wake())) return;
    report.hw=csr[HW];
    report.gp=csr[GP];
    p[7][0]=0x1111111111111111ull;
    p[8][0]=0x2222222222222222ull;
    attempt((u64)p[7],report.first);
    report.flags=!quiet();
    if ((report.step=wake())) return;
    attempt((u64)p[8],report.refused);
    report.flags|=!quiet()<<1;
    if ((report.step=wake())) return;
    p[7][0]=0x3333333333333333ull;
    attempt((u64)p[7],report.again);
    report.flags|=!quiet()<<2;
    report.reset=csr[RESET];
    report.stage=5;
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,21); put(dst+2,0); return 4; }
    if (n<24 || n>26 || size<sizeof(report)) return -1;
    /* One probe for each activation. A repeated read repeats nothing. */
    if (n==25 && report.stage==3) probe();
    /* Leave the unit as the first program found it. No record, no fault. */
    if (n==26 && report.stage && !report.off) {
        if (csr) quiet();
        ((struct owner *)p[TABLES])->magic=0;
        report.off=1+!command(TE,0,WAIT*tick);
        faults()[3]=1u<<31;
        vtd[0x34/4]=1;
    }
    if (report.stage) report.flags=(report.flags&7)|vtd[7]>>31<<3;
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
