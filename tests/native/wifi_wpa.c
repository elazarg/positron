#define POS_VERSION 77
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <string.h>
/* Synthetic known-answer test. The 32-byte inputs start at 0, 32
 * and 64. Expected values computed independently with Python hmac
 * and cryptography.hazmat.primitives.keywrap.aes_key_wrap. */
static const u8 wrapped[56]={
    0x69,0x44,0x15,0xda,0x78,0x47,0x6e,0x56,0x50,0x9c,0x2f,0x0c,0xc9,0xe5,0x13,0xd3,
    0x9c,0x02,0x6c,0x70,0x07,0x54,0x47,0xf8,0x40,0xd9,0xf6,0xb8,0xef,0xbb,0x29,0x4d,
    0x47,0x86,0x9f,0x82,0x4e,0x92,0x47,0xb4,0xd0,0xb8,0x01,0x7c,0xa6,0xe2,0x99,0xc2,
    0x38,0x21,0x3e,0xa9,0xbc,0x72,0xa0,0x9a,
};
static const u8 two[16]={
    0x21,0x6c,0xb9,0x45,0x62,0xc1,0x93,0xfc,0x94,0x04,0x15,0x00,0xa8,0xef,0xb1,0xf2,
};
static const u8 three[16]={
    0x32,0xeb,0x73,0x5c,0x29,0x2d,0xef,0x18,0x73,0xfd,0xa2,0xcb,0x2e,0xd9,0x3f,0x77,
};
static const u8 four[16]={
    0xad,0xd2,0x15,0x59,0xb8,0x0b,0x4a,0x94,0xdf,0xe0,0xfe,0xeb,0x3f,0xac,0x43,0x6b,
};
static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static void stop_before_reply(int ack) {
    u32 regs[16]={0};
    u8 out[128];
    csr=regs; tick=100000;
    regs[RESET]=ack ? 0x100 : 0;
    report.stage=4; profile.stage=3; link_test.stage=0;
    /* No valid invitation. Stop on refusal without another request.
     * Reuse DMA pages only after a positive hardware acknowledgement. */
    struct owner *record=(void *)pages[TABLES];
    record->state=QUARANTINED;
    pages[7][5]=pages[EXTRA+CMD][3]=pages[12][1]=7;
    handshake.ptk[0]=42;
    assert(positron(0,REPORT,36,out,sizeof(out))==sizeof(link_test));
    assert(!handshake.ptk[0] && link_test.stage==1 && !link_test.tx);
    assert(report.stage==(ack ? 5u : 6u) && wpa.cleared==(u32)ack);
    assert(record->state==(ack ? STOPPED : QUARANTINED));
    assert(pages[7][5]==(ack ? 0u : 7u));
    assert(pages[EXTRA+CMD][3]==pages[7][5] && pages[12][1]==pages[7][5]);
    regs[RESET]=0;
    assert(positron(0,REPORT,27,out,sizeof(out))==sizeof(report));
    assert(!regs[RESET]);
    assert(positron(0,REPORT,29,out,sizeof(out))==-1);
    csr=0;
}
static void extended_security(void) {
    u8 beacon[100]={0}, data[56]={0};
    memset(beacon+4,255,6);
    beacon[32]=100; beacon[34]=17;
    beacon[37]=24;
    copy(beacon+38,network,24);
    beacon[62]=3; beacon[63]=1; beacon[64]=1;
    copy(beacon+65,rsn_ie,sizeof(rsn_ie));
    const u8 ext[]={244,1,0x20};
    const u8 header[]={221,22,0,15,172,1,1,0};
    copy(beacon+87,ext,sizeof(ext));
    copy(beacon+90,ext,sizeof(ext));
    assert(!group_beacon(beacon,93)); /* repeated extension */
    assert(!group_beacon(beacon,89)); /* truncated */
    beacon[89]=0x21;
    assert(!group_beacon(beacon,90)); /* contradicts advertised size */
    beacon[89]=0x20;
    assert(group_beacon(beacon,90) && handshake.ext_len==3);
    copy(data,beacon+65,25);
    copy(data+25,header,sizeof(header));
    data[49]=221;
    assert(!group_key_data(data,56));
    data[24]^=0x20;
    assert(group_key_data(data,56)==15);
    data[24]^=0x20;
    data[25]=244;
    assert(group_key_data(data,56)==15);
    data[25]=221;
    assert(group_key_data(data,48)==10);
    data[55]=1;
    assert(group_key_data(data,56)==14);
    data[55]=0;
    assert(group_beacon(beacon,87) && !handshake.ext_len);
    assert(group_key_data(data,56)==15);
    assert(!group_beacon(beacon,93) && !handshake.ext_len);
    erase(&handshake,sizeof(handshake));
}
int main(void) {
    p=pages;
    extended_security();
    stop_before_reply(0);
    stop_before_reply(1);
    struct group_key *slot=(void *)pages[PAIR_SLOT];
    u8 msg[160]={2,3,0,95,2,0,0x8a,0,16};
    msg[16]=1;
    owner[0]=local[0]=2;
    owner[5]=1; local[5]=2;
    for (int i=0;i<32;i++) {
        slot->pmk[i]=i;
        msg[17+i]=32+i;
        handshake.snonce[i]=64+i;
    }
    link_test.tx=2;
    for (int i=0;i<99;i++) assert(key_message(msg,i,slot->pmk)==1);
    assert(key_message(msg,99,slot->pmk)==0 && wpa.first);
    assert(key_message(msg,99,slot->pmk)==0 && wpa.duplicates==1);
    /* A new offer needs a new association, before or after sending M2. */
    for (int sent=0;sent<2;sent++) {
        link_test.tx=2+sent;
        wpa.second=sent;
        msg[16]++;
        assert(key_message(msg,99,slot->pmk)==16);
        assert(handshake.replay[7]==1 && !wpa.mic && !wpa.third);
        msg[16]--;
        msg[17]++;
        assert(key_message(msg,99,slot->pmk)==16);
        assert(handshake.anonce[0]==32 && !wpa.pair_status && !wpa.group_status);
        msg[17]--;
    }
    wpa.second=0;
    link_test.tx=2;
    join_descriptor(3);
    u8 *cmd=(u8 *)pages[EXTRA+CMD]+1536;
    assert(cmd[60]==8 && cmd[61]==1);
    assert(!memcmp(cmd+60+24+8+81,two,16));
    if (!have_aes()) return 0;
    link_test.tx=3;
    wpa.second=1;
    copy(handshake.ap_rsn,rsn_ie,22);
    handshake.ap_len=22;
    msg[3]+=sizeof(wrapped); msg[5]=0x13; msg[6]=0xca;
    msg[98]=sizeof(wrapped);
    copy(msg+99,wrapped,sizeof(wrapped));
    copy(msg+81,three,16);
    assert(key_message(msg,155,slot->pmk)==4);
    msg[16]=2; msg[20]^=1;
    assert(key_message(msg,155,slot->pmk)==3);
    msg[20]^=1; msg[82]^=1;
    assert(key_message(msg,155,slot->pmk)==5 && !wpa.third);
    copy(msg+81,three,16);
    msg[99]^=1; eap_mic(msg,155);
    assert(key_message(msg,155,slot->pmk)==6 && !wpa.third);
    copy(msg+81,three,16);
    copy(msg+99,wrapped,sizeof(wrapped));
    handshake.ap_rsn[4]^=2;
    assert(key_message(msg,155,slot->pmk)==7 && !wpa.third);
    handshake.ap_rsn[4]^=2;
    copy(msg+81,three,16);
    copy(msg+99,wrapped,sizeof(wrapped));
    assert(!key_message(msg,155,slot->pmk) && wpa.third && handshake.index==1);
    assert(!key_message(msg,155,slot->pmk) && wpa.duplicates==2);
    for (int i=0;i<16;i++) assert(handshake.gtk[i]==i);
    for (int i=25;i<=26;i++) {
        assert(phy_descriptor(i)==((u32)i<<16|0x17));
        u32 *c=(void *)pages[7];
        assert(c[1]==64 && c[2]==(i==25 ? 0xa0000u : 0x410a0100u));
        assert(!memcmp(c+3,i==25 ? handshake.ptk+32 : handshake.gtk,16));
        for (int j=7;j<18;j++) assert(!c[j]);
    }
    join_descriptor(4);
    assert(!memcmp(cmd+256+60+24+8+81,four,16));
    erase(&handshake,sizeof(handshake));
    for (u32 i=0;i<sizeof(handshake);i++) assert(!((u8 *)&handshake)[i]);
}
