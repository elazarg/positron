/* Load the cached INIT or runtime firmware into the Predator's radio and watch
 * for its ALIVE message. An earlier program left the radio awake with
 * a receive ring and the loader page. Each piece is copied to
 * the one page the loader may read. Sections and their order follow
 * Linux v6.12 iwlwifi for this file, which was verified in RAM. */
#include "wifi_live.h"

/* 66..76 reproduce the measured releases. The current station family
 * has a distinct header and a terminal outcome for a changed exchange. */
#define CURRENT_STATION (POS_VERSION >= 77 && POS_VERSION <= 85)
#define LONG_DISCOVERY (POS_VERSION == 76 || POS_VERSION == 85)
#define RETRY_LIBRARY (POS_VERSION == 75 || LONG_DISCOVERY)
#define LIBRARY (POS_VERSION == 74 || RETRY_LIBRARY)
#define HANDBOOK (POS_VERSION == 73 || POS_VERSION == 84 || LIBRARY)
#define RESIDENT (POS_VERSION == 72 || POS_VERSION == 83 || HANDBOOK)
#define LINKED (POS_VERSION == 71 || POS_VERSION == 82 || RESIDENT)
#define WINDOW (POS_VERSION == 70 || POS_VERSION == 81 || LINKED)
#define TX24 (POS_VERSION == 69 || POS_VERSION == 80 || WINDOW)
#define TRANSFER (POS_VERSION == 68 || POS_VERSION == 79 || TX24)
#define MESSAGE (POS_VERSION == 67 || POS_VERSION == 78 || TRANSFER)
#define WPA (POS_VERSION == 66 || POS_VERSION == 77 || MESSAGE)
#define JOIN (POS_VERSION == 60 || WPA)
#define AUX_QUEUE (POS_VERSION == 50)
#define STATION (POS_VERSION == 47)
#define DIRECT (POS_VERSION == 46)
#define BEACON (POS_VERSION == 45 || DIRECT)
#define PROFILE (POS_VERSION == 41 || BEACON || STATION || AUX_QUEUE || JOIN)
#define APPLY_PHY (POS_VERSION == 40 || PROFILE)
#define PAGED (POS_VERSION == 38 || APPLY_PHY)
enum { HW=0, INTA=2, FH=4, RESET=8, GP=9, IMAGE=1519568 };
/* Offset in the file, address in the radio and bytes of each section. */
#if POS_VERSION == 35 || PAGED
#include "wifi_runtime.h"
#else
static const u32 section[9][3]={
    {560020,0x00404000,712}, {560744,0x00800000,96704}, {657460,0,152988},
    {810460,0x00456000,113980}, {924452,0x00410000,28928}, {1364324,0x00405000,696},
    {1365032,0xc0080000,65536}, {1430580,0xc0880000,32768}, {1463360,0x80448000,56208}};
#endif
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

#if POS_VERSION == 31 || PAGED
#include "wifi_queues.h"
#endif
#if PAGED
static void poke(u32 at,u32 v) { csr[0x444/4]=(at&0xfffff)|3u<<24; csr[0x44c/4]=v; }
#include "wifi_paging.h"
#if PROFILE
#include "wifi_profile.h"
#endif
#if AUX_QUEUE || JOIN
#include "wifi_aux.h"
#endif
#if STATION || JOIN
#include "wifi_station.h"
#endif
#if BEACON
#include "wifi_beacon.h"
#endif
#if JOIN
#include "wifi_join.h"
#endif
#if APPLY_PHY
#include "wifi_phy.h"
#endif
#if JOIN
#if WPA
#include "wifi_wpa_run.h"
#if MESSAGE
#if !RESIDENT
#include "wifi_message_run.h"
#endif
#if TRANSFER
#include "wifi_transfer_run.h"
#if RESIDENT
#include "wifi_service.h"
#elif LINKED
#include "wifi_linked.h"
#endif
#endif
#endif
#endif
#include "wifi_join_run.h"
#endif
#endif
#if POS_VERSION == 31
#include "wifi_send.h"
#else
#include "wifi_error.h"
#endif
/* The register window as wifi_radio.h finds it. The radio must be
 * awake with bus access, and the record must name the ring. */
static void start(struct service *api) {
    u32 board=0;
    p=(void *)locate(api,&board);
    if (!p || board!=1 || vtd[7]>>30!=3) return;
#if POS_VERSION == 31 || PAGED
    if (!space(api)) return;
#endif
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
#if RESIDENT
    if (!verify_bundle((const void *)((u64)api->hardware-0x2dc9b8+0x120f0))) return;
#endif
    report.stage=2;
}
/* Release the radio's processor, then feed its loader one page at a
 * time. A piece that does not end within 100 ms stops the load there. */
static void load(void) {
    volatile u8 *page=(void *)p[7];
    report.stage=3;
    csr[0x444/4]=0x300c|3u<<24;
    csr[0x44c/4]=1u<<24;
    for (report.at=0; report.at<sizeof(section)/sizeof(section[0]); report.at++) {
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
#if POS_VERSION == 35 || PAGED
        csr[0x1af0/4]|=runtime_status(report.at);
        if (report.at==3) csr[0x1af0/4]=0xffff;
#else
        csr[0x1af0/4]|=(2u<<report.at)-1;
#endif
    }
#if POS_VERSION != 35 && !PAGED
    csr[0x1af0/4]=0xffff;
#endif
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
#if RESIDENT
    if (op==START) {
        if (n!=0x53564331) return -1;
        start(api);
        return n;
    }
    if (op==ACTION) return service_action(n,dst,size);
    if (op==PAUSE || op==TICK) {
        if (!report.stage || report.stage>=5) return 0;
        if (op==TICK) {
            if (!service.phase || service.phase==CLOSED) return 0;
            int rc=service_tick();
            if (!rc) return 0;
            link_test.error=rc;
        } else link_test.error=33;
        goto stop_before_reply;
    }
    if (op==REPORT && n>=41) return service_report(n,dst,size);
#else
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
#endif
    if (op!=REPORT) return 0;
#if PAGED
#if JOIN
#if WPA
#if MESSAGE
#if TRANSFER
#if LINKED && !RESIDENT
    if (n==41 && size>=sizeof(series)) {
        copy(dst,(const u8 *)&series,sizeof(series));
        return sizeof(series);
    }
#endif
    if (n==40 && size>=sizeof(transfer)) {
        copy(dst,(const u8 *)&transfer,sizeof(transfer));
        return sizeof(transfer);
    }
#endif
    if (n==39 && size>=sizeof(message)) {
        copy(dst,(const u8 *)&message,sizeof(message));
        return sizeof(message);
    }
#endif
    if (n==38 && size>=sizeof(wpa)) {
        copy(dst,(const u8 *)&wpa,sizeof(wpa));
        return sizeof(wpa);
    }
#endif
    if (n==37 && size>=sizeof(scheduling)) {
        copy(dst,(const u8 *)&scheduling,sizeof(scheduling));
        return sizeof(scheduling);
    }
    if (n==36 && size>=sizeof(link_test)) {
        if (!link_test.stage && report.stage==4 && profile.stage==3) {
#if MESSAGE
            hash256=(void *)((u64)api->hardware-0x2dc9b8+0x81a0);
#endif
            try_group();
#if RESIDENT
            if (!service.phase || link_test.error) goto stop_before_reply;
#elif WPA
#if MESSAGE
#if TRANSFER
            clear_transfer();
#endif
            erase(&challenge_data,sizeof(challenge_data));
#endif
            erase(&handshake,sizeof(handshake));
            /* Do not depend on another Bluetooth request to stop DMA
             * and clear the command buffers containing the installed keys. */
            goto stop_before_reply;
#endif
        }
        copy(dst,(const u8 *)&link_test,sizeof(link_test));
        return sizeof(link_test);
    }
    if (link_test.stage && (n==26 || n==28 || n==29)) return -1;
#endif
#if AUX_QUEUE
    if (n==35 && size>=sizeof(aux)) {
        if (!aux.stage && report.stage==4 && profile.stage==3) aux_cycle();
        copy(dst,(const u8 *)&aux,sizeof(aux));
        return sizeof(aux);
    }
    if (aux.stage && (n==26 || n==28 || n==29)) return -1;
#endif
#if STATION
    if (n==34 && size>=sizeof(station)) {
        if (!station.stage && report.stage==4 && profile.stage==3) station_cycle();
        copy(dst,(const u8 *)&station,sizeof(station));
        return sizeof(station);
    }
    if (station.stage && (n==26 || n==28 || n==29)) return -1;
#endif
#if BEACON
    if (n==33 && size>=sizeof(beacon)) {
        if (!beacon.stage && report.stage==4 && profile.stage==3) listen_once(api);
        copy(dst,(const u8 *)&beacon,sizeof(beacon));
        return sizeof(beacon);
    }
    /* Do not expose the receive buffers or tables after the listen step. */
    if (beacon.stage && (n==26 || n==28 || n==29)) return -1;
#endif
#if PROFILE
    if (n==32 && size>=sizeof(profile)) {
        if (!profile.stage && report.stage==4 && phy.stage==3) read_profile();
        copy(dst,(const u8 *)&profile,sizeof(profile));
        return sizeof(profile);
    }
#endif
#if APPLY_PHY
    if (n==31 && size>=sizeof(phy)) {
        if (!phy.stage && report.stage==4 && paging.stage==4) configure_phy(api);
        copy(dst,(const u8 *)&phy,sizeof(phy));
        return sizeof(phy);
    }
#endif
    if (n==30 && size>=sizeof(paging)) {
        if (!paging.stage && report.stage==4) page_command();
        copy(dst,(const u8 *)&paging,sizeof(paging));
        return sizeof(paging);
    }
#endif
    if (n==14 && size>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
#if POS_VERSION == 31
    if ((n==30 || n==31) && size>=sizeof(tx)) {
        if (!tx.stage && report.stage==4) send(n==30);
        if (tx.stage) tx.faults=vtd[0x34/4];
        copy(dst,(const u8 *)&tx,sizeof(tx));
        return sizeof(tx);
    }
#else
    if (n==28 && size>=128 && report.stage>=3 && report.stage<5) { why((u32 *)dst); return 128; }
#endif
    /* The second receive buffer, for a second message. */
    if (n==29 && size>=128 && report.stage>=3) { copy(dst,(const u8 *)p[12],128); return 128; }
    if (n<24 || n>27 || size<sizeof(report)) return -1;
    /* A repeated read loads nothing twice. Page 26 only looks. */
    if (n==25 && report.stage==2) load();
    if (n==26 && report.stage>=3 && report.stage<5) look();
    if (n==27 && report.stage && report.stage<5) {
#if WPA
stop_before_reply:
#endif
#if RESIDENT
        service_close(link_test.error);
#endif
        quiet();
#if BEACON
        if (report.stage==5 && beacon.stage) clear_receive();
#elif STATION
        if (report.stage==5 && station.stage) clear_receive();
#elif AUX_QUEUE
        if (report.stage==5 && aux.stage) clear_receive();
#elif JOIN
        if (report.stage==5 && link_test.stage) {
            clear_receive();
            for (u32 i=0;i<512;i++) p[EXTRA+CMD][i]=0;
#if WPA
            for (u32 i=0;i<512;i++) p[7][i]=0;
#endif
        }
#endif
#if PAGED
        if (report.stage==5 && paging.mapped) {
#if RESIDENT
            restore_receive();
#if HANDBOOK
            restore_handbook();
#endif
#endif
            restore_cache();
            u8 digest[32];
            ((void (*)(const u8 *,u32,u8 *))((u64)api->hardware-0x2dc9b8+0x81a0))(fw,IMAGE,digest);
            paging.restored=1;
            for (u32 i=0;i<32;i++) if (digest[i]!=expected[i]) paging.restored=0;
        }
#endif
    }
#if RESIDENT
    if (report.stage>=5) service.cleared=wpa.cleared=report.stage==5;
    if (op!=REPORT) return 0;
#endif
#if WPA
    if (n==36) {
        wpa.cleared=report.stage==5;
        copy(dst,(const u8 *)&link_test,sizeof(link_test));
        return sizeof(link_test);
    }
#endif
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
