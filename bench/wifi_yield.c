/* The replacement on the Predator. It adopts the record an earlier
 * program left and takes the radio's page only after the unit refuses
 * the radio. The radio's loader only reads, so every probe is a read. */
#include "wifi_live.h"
#include "wifi_radio.h"

static struct {
    u32 stage, step, timeout, busy, stopped, stale, revoked, fault, claimed, late, enabled;
} report;
static volatile u64 (*p)[512], *leaf;
static struct owner *own;

/* The radio wakes and reads the page once. 1 when the copy reached its
 * RAM. 2 when the unit refused exactly that read and its RAM holds
 * something else. The radio is reset either way. */
static u32 attempt(void) {
    volatile u32 *fault=faults();
    fault[3]=1u<<31;
    vtd[0x34/4]=1;
    if ((report.step=wake())) return 0;
    begin((u64)p[7]);
    u32 ended=!wait(csr+FH,1,1,100*tick);
    csr[0x40c/4]=SRAM;
    u32 same=csr[0x41c/4]==(u32)p[7][0];
    quiet();
    u64 record=*(volatile u64 *)(fault+2);
    if (!(vtd[0x34/4]&3)) return ended && same;
    report.fault=(record&65535)|((record>>32)&255)<<16;
    return !ended && !same && report.fault==(WIFI|6<<16) && record>>62==3 &&
           *(volatile u64 *)fault==(u64)p[7] ? 2 : 0;
}
/* Wait for the transfer in flight, stop the radio, remove the mapping,
 * flush and probe. The page stays quarantined unless every step is
 * observed. The read before the flush is a control. */
static int retire(u64 deadline) {
    own->state=QUARANTINED;
    if (wait(csr+FH,1,1,deadline)) return -1;
    report.stopped=!quiet();
    if (!report.stopped) return -1;
    *leaf=0;
    sync(leaf,8);
    p[7][0]+=16;
    report.stale=attempt();
    if (!report.stale || flush(WAIT*tick)) return -1;
    p[7][0]+=16;
    report.revoked=attempt();
    if (report.revoked!=2) return -1;
    own->requester=0;
    own->state=FREE;
    return 0;
}
static int claim(void) {
    if (own->state!=FREE || own->requester) return -1;
    own->state=HELD;
    for (u32 i=0; i<512; i++) p[7][i]=0x0123456789abcdefull+i;
    return 0;
}
/* The radio starts a read of fresh contents. Retire the page with the
 * host's deadline and try to take it. Zero ends before the read does. */
static void yield(u64 deadline) {
    p[7][0]=0x5a5a1200+ ++report.stage;
    if ((report.step=wake())) return;
    begin((u64)p[7]);
    report.timeout=retire(deadline)!=0;
    report.busy=!(csr[FH]&1);
    report.claimed=!claim();
}

static void start(struct service *api) {
    u32 board=0;
    p=(void *)locate(api,&board);
    if (!p || board!=1 || vtd[7]>>30!=3 || vtd[0x34/4]) return;
    own=(void *)p[TABLES];
    tick=api->clock;
    (void)command;
    if ((leaf=adopt(own,p)) && !radio(api)) report.stage=1;
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,26); put(dst+2,0); return 4; }
    if (n<24 || n>27 || size<sizeof(report)) return -1;
    /* A repeated read must not repeat a step. */
    if (n==25 && report.stage==1) yield(0);
    if (n==26 && report.stage==2 && report.timeout && !report.claimed) yield(WAIT*tick);
    /* The radio tries again after the page changed hands. */
    if (n==27 && report.stage==3 && report.claimed) { report.stage=4; report.late=attempt(); }
    if (report.stage) report.enabled=vtd[7]>>31;
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
