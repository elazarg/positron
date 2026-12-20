/* In-memory registers and queues shared by the two station tests. */
#include "ble/seed.h"
#include "../../bench/wifi_keys.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static u64 simulated_clock=100000000;
static u32 next_nonce;
static int nonce(u8 *out) {
    /* A full input check runs past the first 256 test challenges. */
    next_nonce++;
    memset(out,0,32);
    memcpy(out,&next_nonce,sizeof(next_nonce));
    return 1;
}
#define ticks() (simulated_clock+=10)
#define random32 nonce
#ifndef POS_VERSION
#define POS_VERSION 72
#endif
#include "../../bench/wifi_load.c"
#undef random32
#define rotate rotate_sha256
#include "../../gate/x86/ble/auth.c"
#undef rotate
_Noreturn void stop(u32 code) { (void)code; abort(); }

static u64 pages[EXTRA+COUNT+4][512] __attribute__((aligned(2097152)));
static u32 registers[4096], unit[64], rx_pn, slot_count;

static u32 *event(u32 h,u32 size) {
    u32 slot=phy.consumed%16;
    assert(rx_available(phy.consumed,p[10][256])==0);
    assert((csr[0x1c80/4]&511)==((phy.consumed/8+2)*8&511));
    assert((p[8][phy.consumed&511]&4095)==slot+1);
    ((volatile u32 *)p[10])[phy.consumed&511]=slot+1;
    p[10][256]=(phy.consumed+1)&511;
    u32 *r=(void *)rx_buffer(slot);
    memset(r,0,4096);
    r[0]=size+4;
    r[1]=h;
    slot_count++;
    return r+2;
}
static struct service api;
static void turn(void) {
    simulated_clock+=500;
#if HANDBOOK
    /* Bad data and lost replies exercise the station's local stop. */
    assert(!positron(&api,TICK,0,0,0));
#else
    (void)api;
    assert(service_tick()==0);
#endif
}
static u8 *packet(u32 n) {
    u32 *r=event(0x800000c1,n+40+48);
    r[0]=40+n;
    r[3]=0xa4f;
    r[8]=1<<16;
    u8 *m=(u8 *)(r+12);
    m[0]=8; m[1]=0x42;
    memcpy(m+4,local,6); memcpy(m+10,owner,6); memcpy(m+16,owner,6);
    m[27]=0x20;
    put(m+24,++rx_pn);
    put(m+28,rx_pn>>16);
    memcpy(m+32,message_llc,8);
    return m+40;
}
static u8 *outgoing(void) {
    u32 step=link_test.tx_done+1, index=(step-1)&255;
    assert(step<=link_test.tx && csr[0x460/4]==(0x500|(link_test.tx&255)));
    u8 *d=(u8 *)p[tx_page(index)]+128*(index%32);
    assert(d[3]==3);
    u8 *cmd=step==5 ? (u8 *)p[EXTRA+CMD]+2048 : (u8 *)p[7];
    if (service.phase==RETURNING) {
        u32 part=object.index-(link_test.tx-step);
        cmd+=1280*(part%3);
        assert(word(cmd+108)==part);
    }
    assert(cmd[2]==index && cmd[3]==5);
    assert(packet_number(cmd+84)==step-4);
    if (service.phase==CHALLENGE)
        assert(!memcmp(cmd+100,LIBRARY ? "POS1OPEN" : HANDBOOK ? "POS1BOOK" : "POS1LIVE",8));
    return cmd;
}
static void finish_transmit(u32 status) {
    u32 index=outgoing()[2];
    u32 *r=event(0x0500001c|(index<<16),44);
    r[0]=1; r[9]=status; r[10]=(index+1)&255;
    turn();
}
static void complete(void) { finish_transmit(1); }
static void paging_test(void) {
    static u8 source[IMAGE];
    for (u32 i=0;i<IMAGE;i++) source[i]=i*13+i/107;
    fw=(void *)p[16];
    memcpy((void *)fw,source,IMAGE);
    struct boot_info boot={.image_base=(u64)source-BUNDLE_FW,.image_size=BUNDLE_FW+IMAGE-1};
    assert(!verify_bundle(&boot));
    boot.image_size++;
    source[IMAGE-1]^=1;
    assert(!verify_bundle(&boot) && !map_cache());
    source[IMAGE-1]^=1;
    assert(verify_bundle(&boot) && map_cache());
    u32 at=first_page();
    assert(p[6][at]==((u64)p[CSS]|1));
    assert(!memcmp((void *)p[CSS],source+1115324,664));
    assert(!memcmp((void *)p[DATA],source+1116000,4096*PAGES));
    for (u32 i=0;i<64;i++) {
        if (i<PAGES) {
            assert(p[6][at+1+i]==((u64)p[DATA+i]|3));
            p[DATA+i][i]^=1;
        } else assert(p[6][at+1+i]==((u64)p[PAD]|1));
    }
    for (u32 i=0;i<8;i++) p[8][i]=i+1;
    csr[0x1c80/4]=8;
    p[6][at+72]=1;
    assert(!extend_receive() && !p[8][8] && !p[6][at+65]);
    p[6][at+72]=0;
    assert(extend_receive() && !extend_receive());
    for (u32 i=0;i<8;i++) {
        assert(p[6][at+65+i]==((u64)p[16+i]|3));
        assert(((p[8][8+i]>>12)&511)==at+65+i);
        assert(rx_buffer(8+i)==(void *)p[16+i]);
        assert(!p[16+i][511]);
        p[16+i][511]=42;
    }
    restore_receive();
    restore_cache();
    assert(workspace.changed_pages==PAGES && workspace.changed_bytes==PAGES);
    assert(!memcmp(fw,source,IMAGE));
    paging.mapped=0; /* The test station starts after a synthetic association. */
}
static void setup(void) {
    (void)random32;
    p=pages+4; hash256=sha256;
    tick=1000; csr=registers; vtd=unit;
    vtd[7]=0xc0000000; csr[GP]=0x08000009;
    link_test.tx=link_test.tx_done=4;
    link_test.tx_status=wpa.fourth=1;
    traffic.beacons=1;
    traffic.successes=traffic.completions=4;
    struct group_key *slot=(void *)p[PAIR_SLOT];
    slot->since=simulated_clock; slot->clock=tick;
    paging_test();
    for (u32 i=TFD+1;i<COUNT;i++) p[6][bus(i)>>12&511]=mapping(i);
    assert(aux_space());
    assert(p[6][bus(COUNT)>>12&511]==((u64)p[TX_TAIL]|1));
    assert(tx_page(223)==EXTRA+COUNT-1 && tx_page(224)==TX_TAIL);
    assert(rx_available(511,0)==1 && rx_available(511,8)==9 && rx_available(512,1)==1);
    assert(rx_available(511,9)==-1 && rx_available(510,1)==3);
    assert(rx_available(1024,512)==-1 && rx_available(512,17)==-1);
    service_open();
    report.stage=4;
    csr[RESET]=0x100;
}
