#define POS_VERSION 71
#include "../../bench/wifi_load.c"
#define rotate rotate_sha256
#include "../../gate/x86/ble/auth.c"
#undef rotate
#include <assert.h>
#include <stdlib.h>
#include <string.h>

_Noreturn void stop(u32 code) { (void)code; abort(); }
static u64 pages[EXTRA+COUNT+4][512] __attribute__((aligned(2097152)));

int main(void) {
    p=pages+4;
    hash256=sha256;
    assert(CHALLENGE_STEP==5 && SEND_END==32);
    u8 *bc=(u8 *)p[EXTRA+CMD]+3200;
    u8 key[32]={0}, packet[112]={0};
    wpa.fourth=1;
    /* Cross each descriptor page, including the final usable slot.
     * No second copy beyond the first 64 scheduler entries. */
    for (u32 step=5;step<=SEND_LIMIT;step++) {
        challenge_step=step;
        challenge_data.request[8]=step;
        sign_message(key);
        join_descriptor(step);
        u32 i=step-1;
        u8 *slot=(u8 *)p[EXTRA+TFD+1+i/32]+128*(i%32);
        u8 *frame=(step==5 ? (u8 *)p[EXTRA+CMD]+2048 : (u8 *)p[7])+60;
        assert(slot[3]==3 && word(bc+2*i)==32);
        if (i<64) assert(word(bc+512+2*i)==32);
        assert(frame[24]==step-4 && !memcmp(frame+40,"POS1FLOW",8));
        assert(!memcmp(frame+40,challenge_data.request,72));
    }
    for (u32 i=640;i<896;i++) assert(!bc[i]);
    /* Object cleanup cannot reset the association's receive cursor. */
    object.pn=19;
    object.data=(u8 *)pages;
    memset(object.data,0x33,OBJECT);
    transfer.confirmed=OBJECT;
    message.verified=MESSAGE_BYTES;
    next_object();
    assert(!message.verified && !object.data && !transfer.confirmed && object.pn==19);
    for (u32 i=0;i<OBJECT;i++) assert(!((u8 *)pages)[i]);
    challenge_step=link_test.tx=27;
    sign_message(key);
    message.sent=72;
    packet[0]=8; packet[1]=0x42; packet[24]=19; packet[27]=0x20;
    copy(packet+32,message_llc,8);
    copy(packet+40,challenge_data.reply,72);
    receive_message(packet,112,0xa4f,0);
    assert(!message.verified);
    packet[24]++;
    receive_message(packet,112,0xa4f,0);
    assert(message.verified==72 && object.pn==20);
    link_test.tx=link_test.tx_done=SEND_END;
    assert(transfer_send(0,NEXT,0)==25);
    link_test.tx=link_test.tx_done=SEND_LIMIT-27;
    assert(linked_transfers(0)==29);
    u8 page[128];
    assert(positron(0,REPORT,41,page,128)==128 && !memcmp(page,&series,128));
    assert(positron(0,REPORT,41,page,127)==-1);
}
