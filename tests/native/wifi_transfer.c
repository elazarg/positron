#ifndef POS_VERSION
#define POS_VERSION 68
#endif
#include "../../bench/wifi_load.c"
#define rotate rotate_sha256
#include "../../gate/x86/ble/auth.c"
#undef rotate
#include <assert.h>
#include <stdlib.h>
#include <string.h>

_Noreturn void stop(u32 code) { (void)code; abort(); }
static u64 pages[EXTRA+COUNT+4][512] __attribute__((aligned(2097152)));
static u8 source[OBJECT];
static u32 frame[320];

/* Known answers independent of the driver, shared with the Python test. */
static void check_tag(const u8 *tag,const char *hex) {
    const char *digits="0123456789abcdef";
    for (u32 i=0;i<32;i++)
        assert(digits[tag[i]>>4]==hex[i*2] && digits[tag[i]&15]==hex[i*2+1]);
}

int main(void) {
    p=pages+4;
    hash256=sha256;
    u8 key[32],nonce[32];
    for (u32 i=0;i<32;i++) { key[i]=i; nonce[i]=i+32; }
    for (u32 i=0;i<OBJECT;i++) source[i]=31*i+i/PART;
    start_transfer(key,nonce);
    u8 *stage=(void *)pages;
    object.data=stage;
    object.kind=NEXT;
    object.pn=1;
    u8 *m=(u8 *)(frame+12), *b=m+40;
    copy(owner,(const u8[]){2,0,0,17,34,51},6);
    copy(local,(const u8[]){2,0,0,68,85,102},6);
    frame[0]=40+76+PART;
    frame[3]=0xa4f; frame[8]=1<<16;
    m[0]=8; m[1]=0x42;
    copy(m+4,local,6); copy(m+10,owner,6); copy(m+16,owner,6);
    m[24]=1; m[27]=0x20;
    copy(m+32,message_llc,8);
    wpa.fourth=1;
    link_test.tx=6;
    join_descriptor(6);
    u32 *cmd=(void *)p[7];
    u8 *tx=(u8 *)(cmd+15);
    assert(cmd[0]==0x0505001c && cmd[1]==0x10000070 && tx[24]==2);
    assert(cmd[4]==0x800d);
    check_tag(tx+80,"c2a72e790b82cb0b92ae9bc25996784b5131126c1c03e47507a42662bf20d675");
    assert(next_window(0)==15 && next_window(5)==58 && next_window(65535)==0);
    copy(b,(const u8 *)"POS1DATA",8);
    hash256(source,OBJECT,b+12);
    check_tag(b+12,"d56d21f65441a684b143b167532770ef0d0c9fa32b40cc869c9265dfa658a9ef");
    for (u32 i=0;i<PARTS;i++) {
        if (!(i%4)) object.goal=next_window(transfer.down);
        put(b+8,i);
        copy(b+76,source+PART*i,PART);
        block_tag(b+44,b,b+76);
        if (!i) {
            check_tag(b+44,"55ee2ef004199ab2723601d0d59fc285890ce04a51055f4d39208485c79b959f");
            station_receive(frame,sizeof(frame)); /* PN already used */
            assert(transfer.duplicates==1 && !transfer.down);
            for (u32 n=0;n<1100;n++) assert(!transfer_packet(b,n));
            for (u32 at=0;at<1100;at++) {
                b[at]^=1;
                assert(!transfer_packet(b,1100));
                b[at]^=1;
            }
            assert(!transfer.down);
        }
        if (i==1) {
            b[12]^=1;
            block_tag(b+44,b,b+76);
            assert(!transfer_packet(b,1100)); /* valid tag, different object */
            b[12]^=1;
            block_tag(b+44,b,b+76);
        }
        assert(!check_download());
        m[24]++;
        station_receive(frame,sizeof(frame));
        assert(object.pn==i+2 && transfer.down==(2u<<i)-1);
        assert(transfer_ready()==(i%4==3));
        assert(transfer_packet(b,1100)); /* duplicate cannot overwrite the part */
    }
    assert(!memcmp(stage,source,OBJECT));
    stage[15]^=1;
    assert(!check_download());
    stage[15]^=1;
    assert(check_download() && transfer.checked==OBJECT);
    object.kind=BACK;
    for (u32 i=0;i<PARTS;i++) {
        object.index=i;
        join_descriptor(10+i);
        cmd=(u32 *)p[7]+(WINDOW ? 320*(i%3) : 0);
        tx=(u8 *)(cmd+15);
        assert(cmd[4]==(TX24 ? 0x8009 : 0x800d));
        assert(cmd[1]==0x10000474 && tx[24]==6+i);
        assert(word(tx+48)==i && !memcmp(tx+116,source+PART*i,PART));
        if (!i) check_tag(tx+84,"5b4cc97e19e207cfd898098c2380372c263f29703fca3dc0737ac8060a3710fc");
    }
    object.kind=POLL;
    join_descriptor(26);
    cmd=(void *)p[7];
    tx=(u8 *)(cmd+15);
    assert(cmd[4]==0x800d);
    check_tag(tx+80,"f022efa38b91b45abd0042d8efd3916a904d1762fee96498eaf87367d66ff581");
    assert(!transfer_ready());
    copy(b,(const u8 *)"POS1DONE",8);
    put(b+8,0xfffe);
    erase(b+12,32);
    mac256(b+44,object.key,b,44);
    assert(transfer_packet(b,76) && transfer_ready() && !transfer.confirmed);
    object.receipt=0;
    put(b+8,0xfff0);
    mac256(b+44,object.key,b,44);
    assert(!transfer_packet(b,76)); /* lost bits */
    put(b+8,0xffff);
    mac256(b+44,object.key,b,44);
    assert(!transfer_packet(b,76)); /* wrong final digest */
    copy(b+12,object.digest,32);
    mac256(b+44,object.key,b,44);
    check_tag(b+44,"d8fe6aaf5e336cc0a0ddbf2177499bbffb781fd03027401a2c55126c4f7c32f4");
    b[44]^=1;
    assert(!transfer_packet(b,76));
    b[44]^=1;
    assert(transfer_packet(b,76) && transfer.confirmed==OBJECT);
#if WINDOW
    /* A short write pointer update may expose three commands at once.
     * Check the contents after preparing all three to catch slot overlap. */
    object.kind=BACK;
    object.index=0;
    transfer.up=0;
    join_descriptor(10);
    assert(prepare_window(10)==12 && object.index==2);
    for (u32 i=0;i<3;i++) {
        u8 *saved=(u8 *)p[7]+1280*i+60;
        assert(saved[24]==6+i && word(saved+48)==i);
        assert(!memcmp(saved+116,source+PART*i,PART));
    }
    object.index=5;
    transfer.up=1<<7;
    assert(prepare_window(23)==24 && object.index==6);
    assert(prepare_window(32)==32 && object.index==6);
    assert(transfer.batches==3 && transfer.largest==3);
    u32 completion[11]={1};
    link_test.tx=12; link_test.tx_done=9;
    completion[9]=1;
    assert(!join_notice(0x050a001c,completion,44));
    assert(join_notice(0x0509001c,completion,44));
    assert(!join_notice(0x0509001c,completion,44));
    completion[9]=0x83;
    assert(!join_notice(0x050a001c,completion,44) && link_test.tx_status==0x83);
    link_test.tx_done=9;
    completion[9]=1;
    for (u32 n=9;n<=11;n++) assert(join_notice(0x0500001c+(n<<16),completion,44));
    assert(link_test.tx_done==12 && !join_notice(0x050c001c,completion,44));
#endif
    link_test.tx=32;
    assert(transfer_send(0,POLL,0)==25);
    clear_transfer();
    for (u32 i=0;i<OBJECT;i++) assert(!stage[i]);
    assert(!object.data && !object.pn && transfer.clear);
    u8 out[sizeof(transfer)];
    assert(positron(0,REPORT,40,out,sizeof(out))==sizeof(out));
    assert(!memcmp(out,&transfer,sizeof(out)));
}
