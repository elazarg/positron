/* Apply only the complete local calibration from this INIT cycle.
 * The caller supplies neither the data nor any radio settings. */
enum { RECORDS=11, TOTAL=24748 };
static struct {
    u32 stage, sent, replies, consumed, last, error, faults, events, bytes;
} phy;
static const u8 *item[RECORDS];

/* Order records as the runtime expects. Reject duplicates, gaps and
 * group IDs outside the measured single PAPD and eight TX power groups. */
static int index_records(const u8 *log) {
    u32 at=0, mask=0;
    while (at+6<=TOTAL) {
        u32 type=word(log+at), size=word(log+at+2), group=word(log+at+4);
        if (size<2 || size>3080 || at+4+size>TOTAL) return 0;
        u32 i;
        if (type==1 || type==2) i=type-1;
        else if (type==4 && !group && size==12) i=2;
        else if (type==5 && group<8 && size==3080) i=3+group;
        else return 0;
        if (mask&(1u<<i)) return 0;
        mask|=1u<<i;
        item[i]=log+at;
        at+=4+size;
    }
    return at==TOTAL && mask==(1u<<RECORDS)-1;
}

/* The firmware loader's transfer page is idle after ALIVE. Use it as
 * one writable command buffer, waiting for the reply before reuse.
 * The scheduler's byte-count table stays on its own original page. */
static u32 phy_descriptor(u32 n) {
    volatile u32 *c=(void *)p[7], *d=(void *)p[EXTRA+TFD];
    u32 op, size;
    if (n==1) {
        op=0x98;
        size=4;
        c[2]=3;
    } else if (n==13) {
        /* Antenna mask from this board, runtime defaults at file offset 88. */
        op=0x6a;
        size=12;
        c[2]=0x330018;
        c[3]=0x0f0615db;
        c[4]=0x0f02958b;
#if PROFILE
    } else if (n==14) {
        /* Network coexistence, MPLUT, SYNC2SCO and high band retention. */
        op=0x9b;
        size=8;
        c[2]=1;
        c[3]=0x15;
    } else if (n==15) {
        op=0xc8;
        size=28;
        c[2]=0x105a5a; /* GET_CURRENT, ZZ */
        for (u32 i=3;i<9;i++) c[i]=0;
#endif
#if JOIN
#if WPA
    } else if (n==25 || n==26) {
        op=0x17;
        size=64;
        install_key(c+2,n==26);
#endif
    } else if ((n>=16 && n<=24) || (RESIDENT && n==27)) {
        op=join_command(c+2,n,&size);
#endif
#if AUX_QUEUE
    } else if (n>=16 && n<=20) {
        op=aux_command(c+2,n,&size);
#endif
#if STATION
    } else if (n>=16 && n<=21) {
        op=station_command(c+2,n,&size);
#endif
#if BEACON
    } else if (n==16 || n==17) {
        op=n==16 ? 0xc : 0xd;
        size=passive_command(c+2,n);
#endif
    } else {
#if RESIDENT
        /* Only calibration records 2..12 can use this path. A new command
         * must never index the calibration array, even before submission. */
        if (n<2 || n>=2+RECORDS || !item[n-2]) return 0;
#endif
        op=0x6c;
        const u8 *src=item[n-2];
        size=4+word(src+2);
#if RESIDENT
        if (size<6 || size>3084) return 0;
#endif
        for (u32 i=0;i<size;i++) ((volatile u8 *)(c+2))[i]=src[i];
        phy.bytes+=size;
    }
    c[0]=n<<16|0x100|op;
    c[1]=size;
    d+=32*n;
    d[0]=1u<<24;
    d[1]=(u32)(u64)c;
    d[2]=((u64)c>>32)|((8+size)<<4);
    sync(c,8+size);
    sync(d,128);
    return n<<16|op;
}

static int phy_ready(void) {
    phy.faults=vtd[0x34/4];
    return !phy.faults && vtd[7]>>30==3 && (csr[GP]&0x08000019)==0x08000009;
}
#if RESIDENT
/* Drain at most eight buffers per turn. Waiting for new
 * packets belongs to the receiver loop, never to a background turn. */
#define POLL_ONLY 0xffffffffu
#include "wifi_receive.h"
#endif
static int phy_receive(u32 expected_reply) {
#if RESIDENT
    int poll_only=expected_reply==POLL_ONLY;
    u32 budget=8;
    if (poll_only) expected_reply=0;
#endif
    u64 start=ticks();
    int ack=0;
#if JOIN
    u64 limit=(expected_reply ? 200 : 300)*tick, matched_at=0;
#if RESIDENT
    if (!expected_reply && !link_test.tx) limit=BEACON_WAIT_MS*tick;
#endif
#if TRANSFER
    if (!expected_reply && link_test.tx>CHALLENGE_STEP) limit=(LINKED ? 250 : 100)*tick;
#endif
    while (ticks()-start<limit) {
        if (!expected_reply) {
            if (csr[INTA]&(1u<<25)) {
                scheduling.at_us=(ticks()-start)*1000/tick;
                return 16;
            }
            if (link_test.ended) return 14;
#if WPA
            if (wpa.error) return 18;
            if (wpa.wait) {
                if (wpa.wait==3 ? wpa.first : wpa.third) return 0;
            } else {
#endif
            if (!link_test.tx && link_test.started && link_test.matched) {
                if (!link_test.control) return 0;
                /* Hold the same queue idle past the observed 200 ms watchdog. */
                if (!matched_at) {
                    matched_at=ticks();
                    limit=matched_at-start+300*tick;
                }
                scheduling.idle_us=(ticks()-matched_at)*1000/tick;
                if (scheduling.idle_us>=250000) return 0;
            }
#if RESIDENT
            if (!poll_only)
#endif
            if (link_test.tx && link_test.tx_done==link_test.tx &&
                (link_test.tx_status!=1 || (link_test.tx==1 ? link_test.auth :
#if MESSAGE
#if TRANSFER
                 link_test.tx>CHALLENGE_STEP ? (u32)transfer_ready() :
#endif
                 link_test.tx==CHALLENGE_STEP ? message.verified :
#endif
                 link_test.assoc))) return 0;
#if WPA
            }
#endif
        }
#elif BEACON
    u64 limit=200*tick;
    if (expected_reply==0x11000d) limit=400*tick;
    while (ticks()-start<limit) {
#else
    while (ticks()-start<200*tick) {
#endif
        if (!phy_ready()) return 1;
        u32 i=phy.consumed, end=p[10][256]&0xfff, slot=i%8;
#if RESIDENT
        int pending=rx_available(i,end);
        if (pending<0) return 2;
        if (poll_only && (!pending || !budget--)) return 0;
        if (!pending) { __asm__ volatile("pause"); continue; }
        if ((((volatile u32 *)p[10])[i&511]&0xfff)!=(i&15)+1) return 2;
        volatile u32 *r=rx_buffer(i&15);
#else
        if (i==end) { __asm__ volatile("pause"); continue; }
        /* Stop short of wrapping the 512-entry ring. Reuse only a fully
         * consumed group of eight buffers, as in the shorter trials. */
        enum { RX_LIMIT=LINKED ? 504 : 128 };
        if (end<i || end>i-slot+8 || i>=RX_LIMIT ||
            (((volatile u32 *)p[10])[i]&0xfff)!=slot+1) return 2;
        volatile u32 *r=(void *)p[slot<4 ? 11+slot : EXTRA+slot-4];
#endif
        for (u32 at=0;at<4096;) {
            u32 first=r[at/4], h=r[at/4+1], len=first&0x3fff;
            if (at && (!first || first==0x55550000)) break;
            phy.last=h;
            if (len<4 || len>4092-at || (h&255)==2) return 3;
#if BEACON
            if (expected_reply==0x11000d && ((h&0xfeff)==0xc1 || (h&0xfeff)==0xf)) {
                if (!beacon_event(h,r+at/4+2,len-4)) return 7;
            } else
#endif
#if JOIN
            if (h>>31 || (h&0xfeff)==0x1c) {
                if (!join_notice(h,r+at/4+2,len-4)) return 15;
                phy.events++;
            }
#else
            if (h>>31) phy.events++;
#endif
            else {
#if JOIN
                if (!expected_reply || ack || (expected_reply==0x100500 ? h : h&~0x100u)!=expected_reply) return 4;
                if (expected_reply>>16>=16 && !join_reply(expected_reply,r+at/4+2,len-4)) return 9;
#elif AUX_QUEUE
                if (ack || (expected_reply==0x100500 ? h : h&~0x100u)!=expected_reply) return 4;
                if (expected_reply>>16>=16 && !aux_reply(expected_reply,r+at/4+2,len-4)) return 9;
#else
                if (ack || (h&~0x100u)!=expected_reply) return 4;
#endif
#if PROFILE
                if (expected_reply==0xf00c8 && !profile_reply(r+at/4+2,len-4)) return 6;
#endif
#if STATION
                if ((expected_reply&255)==0x2b &&
                    !binding_reply(expected_reply,r+at/4+2,len-4)) return 8;
#endif
#if BEACON
                if (expected_reply==0x11000d) beacon.ack=1;
#endif
                ack=1;
            }
            at+=(len+4+63)&~63u;
        }
        phy.consumed++;
#if RESIDENT
        if (slot==7) replenish(phy.consumed);
#else
        if (slot==7 && i<RX_LIMIT-1) {
            for (u32 j=0;j<8;j++) {
                volatile u32 *buf=(void *)p[j<4 ? 11+j : EXTRA+j-4];
                for (u32 k=0;k<1024;k+=16) buf[k]=0;
                p[8][i+1+j]=p[8][j];
            }
            sync(p[8]+i+1,64);
            csr[0x1c80/4]=i+9;
        }
#endif
#if BEACON
        if (expected_reply==0x11000d && !beacon.complete) continue;
#endif
        if (ack) return phy_ready() ? 0 : 1;
    }
    return 5;
}

static void configure_phy(struct service *api) {
    phy.stage=1;
    if (paging.stage!=4 || paging.after!=2 || (p[10][256]&0xfff)!=2 ||
        !phy_ready() || p[6][((u64)p[7]>>12)&511]!=((u64)p[7]|3) ||
        *(volatile u32 *)((u64)api->hardware-0x2dc9b8+0x2e7064)>34 ||
        !index_records((const u8 *)((u64)p-14*4096))) return;
#if RESIDENT
    if (!extend_receive()) return;
#endif
    phy.stage=2;
    phy.consumed=2;
    for (u32 i=1;i<=13;i++) {
        if (!phy_ready()) { phy.error=1; return; }
        u32 reply=phy_descriptor(i);
#if RESIDENT
        if (!reply) { phy.error=36; break; }
#endif
        phy.sent=i;
        csr[0x460/4]=i+1;
        phy.error=phy_receive(reply);
        if (phy.error) return;
        phy.replies++;
    }
    phy.stage=3;
}

#if PROFILE
static void read_profile(void) {
    profile.stage=1;
    for (u32 i=14;i<=15;i++) {
        if (!phy_ready()) { profile.error=1; break; }
        u32 reply=phy_descriptor(i);
        csr[0x460/4]=i+1;
        profile.error=phy_receive(reply);
        if (profile.error) break;
        profile.replies++;
        profile.stage++;
    }
    profile.last=phy.last;
    profile.faults=vtd[0x34/4];
}
#endif

#if BEACON
static void listen_once(struct service *api) {
    beacon.stage=1;
    if (!can_listen()) return;
    beacon_hash=(void *)((u64)api->hardware-0x2dc9b8+0x81a0);
    for (u32 n=16;n<=17;n++) {
        if (!phy_ready()) { beacon.error=1; break; }
        u32 reply=phy_descriptor(n);
        u64 start=ticks();
        csr[0x460/4]=n+1;
        beacon.error=phy_receive(reply);
        if (n==17) beacon.elapsed_us=(ticks()-start)*1000/tick;
        if (beacon.error) break;
        beacon.stage++;
    }
    beacon.faults=vtd[0x34/4];
    beacon.cause=csr[INTA];
    if ((beacon.cause&(1u<<25)) && phy_ready()) {
        /* Only the error IDs from the two runtime error tables. */
        csr[0x40c/4]=0x813a34;
        beacon.lmac_error=csr[0x41c/4];
        csr[0x40c/4]=0x8800c8;
        beacon.umac_error=csr[0x41c/4];
    }
}
#endif

#if STATION
static void station_cycle(void) {
    station.stage=1;
    if (profile.stage!=3 || profile.faults || profile.error ||
        profile.country!=0x3030 || profile.source!=7 || profile.count!=51 ||
        !(profile.valid_24&1) || profile.channel_1!=0x34b) return;
    u64 start=ticks();
    station.stage=2;
    for (u32 n=16;n<=21;n++) {
        if (!phy_ready()) { station.error=1; break; }
        u32 reply=phy_descriptor(n);
        station.sent++;
        csr[0x460/4]=n+1;
        station.error=phy_receive(reply);
        if (station.error) break;
        station.replies++;
    }
    station.elapsed_us=(ticks()-start)*1000/tick;
    station.last=phy.last;
    station.faults=vtd[0x34/4];
    station.cause=csr[INTA];
    if ((station.cause&(1u<<25)) && phy_ready()) {
        csr[0x40c/4]=0x813a34;
        station.lmac_error=csr[0x41c/4];
        csr[0x40c/4]=0x8800c8;
        station.umac_error=csr[0x41c/4];
    }
    if (station.replies==6 && station.bound && station.unbound &&
        !station.faults && !(station.cause&0x22000000)) station.stage=3;
}
#endif

#if AUX_QUEUE
static void aux_cycle(void) {
    aux.stage=1;
    if (profile.stage!=3 || profile.faults || profile.error ||
        profile.country!=0x3030 || profile.source!=7 || profile.count!=51 ||
        !(profile.valid_24&1) || profile.channel_1!=0x34b ||
        !phy_ready() || !aux_space()) return;
    aux.initial=prph(0xa02d10);
    if (aux.initial&8) return;
    u64 start=ticks();
    aux.stage=2;
    for (u32 n=16;n<=20;n++) {
        if (!phy_ready()) { aux.error=1; break; }
        if (n==17) {
            csr[0x19d4/4]=bus(TFD+1)>>8;
            csr[0x460/4]=1u<<8; /* queue one, write pointer zero */
        }
        u32 reply=phy_descriptor(n);
        aux.sent++;
        csr[0x460/4]=n+1;
        aux.error=phy_receive(reply);
        if (aux.error) break;
        aux.replies++;
        if (n==18) {
            aux.enabled=prph(0xa02d10);
            aux.read=prph(0xa02c6c);
            aux.write=prph(0xa02c1c);
        }
        if (n==19) aux.disabled=prph(0xa02d10);
    }
    aux.elapsed_us=(ticks()-start)*1000/tick;
    aux.last=phy.last;
    aux.faults=vtd[0x34/4];
    aux.cause=csr[INTA];
    if ((aux.cause&(1u<<25)) && phy_ready()) {
        csr[0x40c/4]=0x813a34;
        aux.lmac_error=csr[0x41c/4];
        csr[0x40c/4]=0x8800c8;
        aux.umac_error=csr[0x41c/4];
    }
    if (aux.replies==5 && (aux.enabled&15)==13 && !(aux.disabled&8) &&
        !((aux.read|aux.write)&255) && !aux.faults && !(aux.cause&0x22000000))
        aux.stage=3;
}
#endif
