/* One synthetic 16 KiB object. The four staging pages are outside the
 * DMA mappings, after this cycle's 24,748 bytes of calibration records. */
enum { PART=1024, PARTS=16, OBJECT=PARTS*PART, ALL_PARTS=65535, NEXT=1, BACK, POLL };
static struct {
    u32 down, up, checked, confirmed, down_us, up_us, reads, writes;
    u32 polls, timeouts, rejected, duplicates, last_size, status, clear, error;
#if WINDOW
    u32 batches, largest;
#endif
} transfer;
static struct {
    u8 key[32], digest[32];
    u8 *data;
    u64 pn;
    u32 kind, index, goal, receipt;
} object;

static void start_transfer(const u8 *key,const u8 *nonce) {
    u8 context[40];
    copy(context,(const u8 *)"POS1FILE",8);
    copy(context+8,nonce,32);
    mac256(object.key,key,context,40);
}

static u64 packet_number(const volatile u8 *iv) {
    u64 n=iv[0]+256*iv[1];
    for (u32 i=4;i<8;i++) n|=(u64)iv[i]<<(8*i-16);
    return n;
}

/* Sign the header and the SHA-256 of the exact block. The header names
 * its index and the expected digest of the entire object. */
static void block_tag(u8 *tag,const u8 *head,const u8 *data) {
    u8 input[76];
    copy(input,head,44);
    hash256(data,PART,input+44);
    mac256(tag,object.key,input,sizeof(input));
}
#if HANDBOOK
#include "wifi_handbook.h"
#else
static u32 transfer_body(u8 *b) {
    if (object.kind==BACK) {
        copy(b,(const u8 *)"POS1BACK",8);
        put(b+8,object.index); put(b+10,0);
        copy(b+12,object.digest,32);
        copy(b+76,object.data+PART*object.index,PART);
        block_tag(b+44,b,b+76);
        return 76+PART;
    }
    copy(b,(const u8 *)(object.kind==NEXT ? "POS1NEXT" : "POS1POLL"),8);
    erase(b+8,32);
    put(b+8,object.kind==NEXT ? transfer.down : transfer.up);
    mac256(b+40,object.key,b,40);
    return 72;
}
#endif
static u32 next_window(u32 mask) {
    u32 need=0, n=0;
    for (u32 i=0;i<PARTS && n<4;i++)
        if (!(mask&(1u<<i))) { need|=1u<<i; n++; }
    return need;
}
static int transfer_ready(void) {
    if (object.kind==NEXT) return (transfer.down&object.goal)==object.goal;
    if (object.kind==POLL) return object.receipt;
    return object.kind==BACK;
}

#if !HANDBOOK
static int transfer_packet(const volatile u8 *b,u32 n) {
    if (n!=76 && n!=76+PART) return 0;
    u8 head[76],tag[32];
    for (u32 i=0;i<76;i++) head[i]=b[i];
    u32 value=word(head+8);
    if (word(head+10)) return 0;
    if (n==76) {
        if (object.kind!=POLL || !same_bytes(head,(const u8 *)"POS1DONE",8)) return 0;
        mac256(tag,object.key,head,44);
        if (!key_equal(tag,head+44,32) || (value&transfer.up)!=transfer.up) return 0;
        if (value==ALL_PARTS) {
            if (!key_equal(head+12,object.digest,32)) return 0;
            transfer.confirmed=OBJECT;
        }
        object.receipt=1;
        transfer.up=value;
        return 1;
    }
    if (object.kind!=NEXT || value>=PARTS || !same_bytes(head,(const u8 *)"POS1DATA",8))
        return 0;
    if (transfer.down&(1u<<value)) { transfer.duplicates++; return 1; }
    if (!(object.goal&(1u<<value))) return 0;
    u8 *dest=object.data+value*PART;
    for (u32 i=0;i<PART;i++) dest[i]=b[76+i];
    block_tag(tag,head,dest);
    if (!key_equal(tag,head+44,32)) return 0;
    if (!transfer.down) copy(object.digest,head+12,32);
    if (!key_equal(object.digest,head+12,32)) return 0;
    transfer.down|=1u<<value;
    return 1;
}
static int check_download(void) {
    u8 digest[32];
    if (transfer.down!=ALL_PARTS) return 0;
    hash256(object.data,OBJECT,digest);
    if (!key_equal(digest,object.digest,32)) return 0;
    transfer.checked=OBJECT;
    return 1;
}
#endif
static void clear_transfer(void) {
#if HANDBOOK
    erase(&receipt,sizeof(receipt));
#else
    if (object.data) erase(object.data,OBJECT);
#endif
    erase(&object,sizeof(object));
    transfer.clear=1;
}
/* As for the first reply, station_receive already checked the outer
 * addresses, channel, descriptor length and CRC. */
static void receive_transfer(const volatile u8 *m,u32 n,u32 status,u32 descriptor) {
    if (!object.data || !wpa.fourth || m[0]!=8 || (m[1]&0xc7)!=0x42 ||
        (m[22]&15) || !same_bytes(m+16,owner,6)) return;
    u32 trailer=(descriptor>>19)&30;
    transfer.last_size=n;
    transfer.status=status&0xfff;
    if ((status&0xfcf)!=0xa4f || (descriptor&(1u<<30)) || n<40+trailer ||
        m[26] || m[27]!=0x20 || !same_bytes(m+32,message_llc,8)) {
        transfer.rejected++;
        return;
    }
    u64 pn=packet_number(m+24);
    if (pn<=object.pn) { transfer.duplicates++; return; }
    if (transfer_packet(m+40,n-40-trailer)) object.pn=pn;
    else transfer.rejected++;
}
