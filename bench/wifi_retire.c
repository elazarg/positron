/* The replacement. It adopts the record the rolled-back driver left and
 * takes the page only after the device has provably lost it. The old
 * driver is gone, so this bank issues every EDU command, including the
 * ones that stand in for a device that is still working. */
#include "wifi_edu.h"

enum { SHORT=10, GENERATION=18 };
static volatile u64 *ctl, *page, *leaf;
static struct owner *own;
static u64 rate;
static struct {
    u32 stage, timeout, busy, refused, landed, drained, stale, revoked,
        source, reason, claimed, late, kept, enabled;
} report;

/* Follow the record to the one leaf that lets the requester reach the
 * page. Every table must lie in the area the old driver zeroed. */
static volatile u64 *adopt(struct owner *o,u64 start,u64 root,u64 device) {
    if (o->magic!=MAGIC || o->state!=HELD || o->requester!=EDU ||
        o->root!=start || root!=start || o->device!=device ||
        (o->page&4095) || o->page<start || o->page>=start+TABLES*4096) return 0;
    u64 entry=start|1, index=0;
    for (u32 level=0; level<6; level++) {
        if (!(entry&1) || (entry&~4095ull)<start || (entry&~4095ull)>=start+TABLES*4096) return 0;
        volatile u64 *table=(void *)(entry&~4095ull);
        index=level==0 ? 0 : level==1 ? EDU*2 : (o->page>>(48-9*(level-1)))&511;
        if (level==5) return table[index]==(o->page|3) ? table+index : 0;
        entry=table[index];
    }
    return 0;
}

/* One commanded device write to a word of the page. 1 when it landed,
 * 2 when the remapper refused exactly that write and nothing changed. */
static u32 attempt(u32 word) {
    u64 before=page[word];
    vtd[0x22c/4]=1u<<31;
    vtd[0x34/4]=1;
    if (vtd[0x34/4] || dma(ctl,0x40000,(u64)(page+word),3,WAIT*rate)) return 0;
    u64 record=*(volatile u64 *)(vtd+0x228/4);
    if (!vtd[0x34/4]) return page[word]==value;
    report.source=record&65535;
    report.reason=(record>>32)&255;
    return page[word]==before && record>>62==2 && report.source==EDU &&
           *(volatile u64 *)(vtd+0x220/4)==(u64)page ? 2 : 0;
}

/* Wait for outstanding work, remove the mapping, flush and probe. The
 * page stays quarantined unless every step is observed. */
static int retire(u64 deadline) {
    own->state=QUARANTINED;
    if (wait((volatile u32 *)&ctl[3],1,0,deadline)) return -1;
    report.drained=page[5]==value;
    *leaf=0;
    __asm__ volatile("mfence" ::: "memory");
    /* Control. Before the flush the stale translation still works. */
    report.stale=attempt(6);
    *(volatile u64 *)(vtd+0xf8/4)=1ull<<63|1ull<<60;
    if (wait(vtd+0xfc/4,1u<<31,0,WAIT*rate) || !(vtd[0xfc/4]&0x0e000000)) return -1;
    report.revoked=attempt(7);
    if (report.revoked!=2) return -1;
    own->requester=0;
    own->state=FREE;
    return 0;
}
static int claim(void) {
    if (own->state!=FREE || own->requester) return -1;
    own->state=HELD;
    for (u32 i=0; i<512; i++) page[i]=~value^i;
    return 0;
}

static void start(struct service *api) {
    u64 base=locate(api,&ctl);
    if (!base || (ctl[3]&1) || vtd[7]>>30!=3 || !(api->config(0x304)&4)) return;
    own=(void *)(base+TABLES*4096);
    leaf=adopt(own,base,*(volatile u64 *)(vtd+8),(u64)ctl);
    if (!leaf) return;
    page=(void *)own->page;
    rate=api->clock;
    report.stage=1;
}
/* A deadline shorter than the transfer. The page must stay reserved. */
static void expire(void) {
    report.stage=2;
    ctl[0]=0x40000;
    ctl[1]=(u64)(page+3);
    ctl[2]=8;
    ctl[3]=3;
    report.timeout=retire(SHORT*rate)!=0;
    report.busy=ctl[3]&1;
    report.refused=claim()!=0;
}
/* The earlier write has landed in the reserved page. Leave another in
 * flight, then retire with enough time and take the page. */
static void reuse(void) {
    report.stage=3;
    report.landed=page[3]==value;
    if (!report.landed || (ctl[3]&1)) return;
    ctl[0]=0x40000;
    ctl[1]=(u64)(page+5);
    ctl[2]=8;
    ctl[3]=3;
    if (retire(WAIT*rate)) return;
    report.claimed=!claim();
}
/* The old device tries again after the page changed hands. */
static void late(void) {
    report.stage=4;
    report.late=attempt(0);
    report.kept=1;
    for (u32 i=0; i<512; i++) report.kept&=page[i]==(~value^i);
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,GENERATION); put(dst+2,0); return 4; }
    if (n<25 || n>27 || size<sizeof(report)) return -1;
    /* A repeated read must not repeat a step. */
    if (n==25 && report.stage==1) expire();
    if (n==26 && report.stage==2 && report.timeout && report.refused) reuse();
    if (n==27 && report.stage==3 && report.claimed) late();
    report.enabled=vtd[7]>>31;
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
