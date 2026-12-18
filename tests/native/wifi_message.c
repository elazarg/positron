#define POS_VERSION 67
#include "../../bench/wifi_load.c"
#define rotate rotate_sha256
#include "../../gate/x86/ble/auth.c"
#undef rotate
#include <assert.h>
#include <stdlib.h>
#include <string.h>

_Noreturn void stop(u32 code) { (void)code; abort(); }

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static u32 rx[50];
static void refused(void) {
    station_receive(rx,sizeof(rx));
    assert(!message.verified);
}

int main(void) {
    /* The same independent Python HMAC vectors as the Linux endpoint test. */
    static const u8 ping[32]={
        0xec,0x99,0x99,0x2a,0xc2,0x07,0xea,0x17,0x44,0x48,0x69,0xf5,0x74,0xde,0xa0,0x6c,
        0xd1,0x74,0x78,0xf8,0x2f,0x0c,0xeb,0xa0,0x90,0x86,0xaa,0x95,0xce,0xd1,0x88,0xa8
    };
    static const u8 pong[32]={
        0x60,0x3e,0x01,0xe0,0x46,0xbb,0x52,0xdb,0xe0,0x12,0x84,0x0c,0xaa,0xdc,0x09,0x6a,
        0x19,0x05,0x99,0x76,0x55,0x19,0x1a,0x37,0x17,0x55,0x2c,0x71,0x69,0xfc,0x5d,0xcb
    };
    p=pages;
    hash256=sha256;
    copy(owner,(const u8[]){2,0,0,17,34,51},6);
    copy(local,(const u8[]){2,0,0,68,85,102},6);
    copy(network,(const u8 *)"DIRECT-12345678-POSITRON",24);
    struct group_key *slot=(void *)pages[PAIR_SLOT];
    for (u32 i=0;i<32;i++) {
        slot->pmk[i]=i;
        challenge_data.request[8+i]=i+32;
        handshake.ptk[16+i]=i+64;
    }
    assert(exchange_message(0)==22 && !message.sent);
    sign_message(slot->pmk);
    assert(key_equal(challenge_data.request+40,ping,32));
    assert(key_equal(challenge_data.reply+40,pong,32));
    join_descriptor(5);
    u32 *c=(u32 *)pages[EXTRA+CMD]+512;
    u8 *m=(u8 *)(c+15);
    u8 *bc=(u8 *)pages[EXTRA+CMD]+3200;
    u8 *d=(u8 *)pages[EXTRA+TFD+1]+512;
    assert(c[0]==0x0504001c && c[1]==0x10000070 && c[5]==0x200);
    assert(key_equal((u8 *)(c+6),handshake.ptk+32,16));
    assert(m[0]==8 && m[1]==0x41 && m[24]==1 && m[27]==0x20);
    assert(key_equal(m+32,message_llc,8) && key_equal(m+40,challenge_data.request,72));
    assert(word(bc+8)==32 && word(bc+520)==32);
    /* The native test process can have virtual addresses above 36 bits. */
    assert(d[3]==3 && word(d+20)==(u16)((88<<4)|(bus(CMD)>>32)));

    u8 *r=(u8 *)(rx+12);
    copy(r,m,112);
    r[1]=0x42;
    copy(r+4,local,6); copy(r+10,owner,6);
    rx[0]=112; rx[3]=0xa4f; rx[8]=1<<16;
    wpa.fourth=1; link_test.tx=5; message.sent=72;
    refused(); /* reflected request */
    copy(r+40,challenge_data.reply,72);
    for (u32 n=0;n<sizeof(rx)-48;n++) if (n!=112) {
        rx[0]=n;
        refused();
    }
    rx[0]=112;
    for (u32 n=0;n<160;n++) station_receive(rx,n);
    assert(!message.verified);
    for (u32 i=0;i<112;i++) {
        if (i==2 || i==3 || i==23 || i==25 || (i>=28 && i<32)) continue;
        r[i]^=1;
        refused();
        r[i]^=1;
    }
    for (u32 i=0;i<12;i++) if (i!=4 && i!=5) {
        rx[3]^=1<<i;
        refused();
        rx[3]^=1<<i;
    }
    rx[0]|=1u<<30;
    refused();
    rx[0]=112; rx[8]=36<<16;
    refused();
    rx[8]=1<<16;
    wpa.fourth=0;
    refused();
    wpa.fourth=1;
    station_receive(rx,160);
    assert(message.verified==72 && message.matched && message.checked);
    u32 seen=message.protected_rx;
    station_receive(rx,160);
    assert(message.protected_rx==seen);
    message.verified=0;
    rx[0]=120|(4u<<20);
    station_receive(rx,168);
    assert(message.verified==72);
    u8 report_bytes[128];
    assert(positron(0,REPORT,39,report_bytes,31)==-1);
    assert(positron(0,REPORT,39,report_bytes,128)==32);
    assert(!memcmp(report_bytes,&message,sizeof(message)));

    /* Neither the challenge nor the expected reply survives a failed start. */
    u32 regs[16]={0};
    csr=regs; tick=100000; regs[RESET]=0x100;
    report.stage=4; profile.stage=3; link_test.stage=0;
    struct service api={0};
    assert(positron(&api,REPORT,36,report_bytes,128)==128);
    u8 zero[sizeof(challenge_data)]={0};
    assert(!memcmp(&challenge_data,zero,sizeof(zero)));
    assert(!pages[EXTRA+CMD][259] && wpa.cleared);
    assert(positron(0,REPORT,29,report_bytes,128)==-1);
}
