/* Load the cached INIT firmware into the Predator's radio and watch
 * for its ALIVE message. An earlier program left the radio awake with
 * a receive ring and seven reachable pages. Each piece is copied to
 * the one page the loader may read. Sections and their order follow
 * Linux v6.12 iwlwifi for this file, which was verified in RAM. */
#include "wifi_live.h"

enum { HW=0, INTA=2, FH=4, RESET=8, GP=9, IMAGE=1519568 };
/* Offset in the file, address in the radio and bytes of each section. */
static const u32 section[9][3]={
    {560020,0x00404000,712}, {560744,0x00800000,96704}, {657460,0,152988},
    {810460,0x00456000,113980}, {924452,0x00410000,28928}, {1364324,0x00405000,696},
    {1365032,0xc0080000,65536}, {1430580,0xc0880000,32768}, {1463360,0x80448000,56208}};
static const u8 expected[32]={
    0x9a,0x0c,0x5d,0x93,0x86,0x46,0x94,0x2f,0x97,0x98,0xe6,0x21,0x25,0x79,0xc2,0x57,
    0x71,0xe4,0xbb,0x44,0x30,0x1c,0xd4,0x09,0xb8,0x2a,0xbe,0x36,0x1c,0xa2,0xc3,0xe0};
static struct {
    u32 stage, at, offset, closed, inta, fh, faults, fault, page, boot[2], gp, packet[20];
} report;
static volatile u64 (*p)[512];
static volatile u32 *csr;
static const u8 *fw;
static u64 tick;

static u32 prph(u32 at) { csr[0x448/4]=(at&0xfffff)|3u<<24; return csr[0x450/4]; }

/* The register window as wifi_radio.h finds it. The radio must be
 * awake with bus access, and the record must name the ring. */
static void start(struct service *api) {
    u32 board=0;
    p=(void *)locate(api,&board);
    if (!p || board!=1 || vtd[7]>>30!=3) return;
    u32 bar=api->config(0x310);
    if ((bar&0x3fff)!=4 || api->config(0x314) || bar<0x80000000 || bar>=0xfec00000 ||
        (api->config(0x304)&6)!=6) return;
    const struct owner *own=(void *)p[TABLES];
    csr=(void *)(u64)(bar&~15u);
    tick=api->clock;
    (void)flush, (void)sync, (void)command;
    if (own->root!=(u64)p || *(volatile u64 *)(vtd+8)!=(u64)p ||
        own->page!=(u64)p[7] || own->requester!=WIFI ||
        own->magic!=MAGIC || own->state!=QUARANTINED || own->device!=(u64)p[8] ||
        csr[0x28/4]!=0x312 || (csr[GP]&0x19)!=9) return;
    report.stage=1;
    u8 digest[32];
    fw=(const u8 *)p+16*4096;
    ((void (*)(const u8 *,u32,u8 *))((u64)api->hardware-0x2dc9b8+0x81a0))(fw,IMAGE,digest);
    for (u32 i=0; i<32; i++) if (digest[i]!=expected[i]) return;
    report.stage=2;
}
/* Release the radio's processor, then feed its loader one page at a
 * time. A piece that does not end within 100 ms stops the load there. */
static void load(void) {
    volatile u8 *page=(void *)p[7];
    report.stage=3;
    csr[0x444/4]=0x300c|3u<<24;
    csr[0x44c/4]=1u<<24;
    for (report.at=0; report.at<9; report.at++) {
        const u32 *s=section[report.at];
        for (report.offset=0; report.offset<s[2]; report.offset+=4096) {
            u32 n=s[2]-report.offset<4096 ? s[2]-report.offset : 4096;
            for (u32 i=0; i<4096; i++) page[i]=i<n ? fw[s[0]+report.offset+i] : 0;
            csr[INTA]=~0u;
            csr[FH]=~0u;
            csr[0x1e20/4]=0;
            csr[0x19c8/4]=s[1]+report.offset;
            csr[0x1948/4]=(u32)(u64)page;
            csr[0x194c/4]=(u32)((u64)page>>32)<<28|n;
            csr[0x1e28/4]=0x101003;
            csr[0x1e20/4]=0x80100000;
            if (wait(csr+FH,1,1,100*tick)) return;
        }
        csr[0x1af0/4]|=(2u<<report.at)-1;
    }
    csr[0x1af0/4]=0xffff;
    csr[0x1af0/4]=0xffffffff;
    report.stage=4;
}
/* What the radio has said and what the unit has refused so far. */
static void look(void) {
    volatile u32 *fault=faults();
    u64 record=*(volatile u64 *)(fault+2);
    report.closed=*(volatile u16 *)((u64)p[10]+2048);
    report.inta=csr[INTA];
    report.fh=csr[FH];
    report.faults=vtd[0x34/4];
    report.fault=(record&65535)|((record>>32)&255)<<16|(u32)(record>>62)<<24;
    report.page=*(volatile u64 *)fault>>12;
    report.boot[0]=prph(0xa01e30);
    report.boot[1]=prph(0xa01e34);
    report.gp=csr[GP];
    for (u32 i=0; i<20; i++) report.packet[i]=((volatile u32 *)p[11])[i];
}
/* Why the firmware stopped. The file names both error tables for its
 * INIT image. Then the receive ring's indexes, two program counters,
 * a power word and the scheduler's mode. */
static void why(u32 *out) {
    static const u32 table[2]={0x0046f3e0,0x008800c4}, more[8]={
        0xa080c0,0xa08180,0xa09808,0xa08080,0xa05c18,0xa05c1c,0xa03440,0xa02da8};
    for (u32 k=0; k<2; k++) {
        csr[0x40c/4]=table[k];
        for (u32 i=0; i<12; i++) out[k*12+i]=csr[0x41c/4];
    }
    for (u32 i=0; i<8; i++) out[24+i]=prph(more[i]);
}
/* Stop its DMA and reset it, as wifi_radio.h does. */
static void quiet(void) {
    csr[RESET]|=0x200;
    int timeout=wait(csr+RESET,0x100,0x100,tick) || csr[RESET]==~0u;
    csr[RESET]|=0x80;
    wait_ticks(6*tick);
    csr[GP]&=~12u;
    /* The off switch accepts only a positive stop acknowledgement. */
    if (timeout) { report.stage=6; return; }
    ((struct owner *)p[TABLES])->state=STOPPED;
    report.stage=5;
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,27); put(dst+2,0); return 4; }
    if (n==28 && size>=128 && report.stage>=3 && report.stage<5) { why((u32 *)dst); return 128; }
    /* The second receive buffer, for a second message. */
    if (n==29 && size>=128 && report.stage>=3) { copy(dst,(const u8 *)p[12],128); return 128; }
    if (n<24 || n>27 || size<sizeof(report)) return -1;
    /* A repeated read loads nothing twice. Page 26 only looks. */
    if (n==25 && report.stage==2) load();
    if (n==26 && report.stage>=3 && report.stage<5) look();
    if (n==27 && report.stage && report.stage<5) quiet();
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
