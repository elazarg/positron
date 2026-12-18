/* An authenticated exchange of public keys. No radio access. */
#include "wifi_live.h"
#include "wifi_keys.h"
#include "wifi_x25519.h"

static volatile u8 offer[56]="POSITRON-WIFI-PAIR-X25519-V1";
static u8 response[33];
static void (*hash256)(const u8 *,u32,u8 *);

/* HKDF-SHA256, 32-byte salt, one block of output. */
static void mac256(u8 *out,const u8 *key,const u8 *data,u32 n) {
    u8 buffer[64+128];
    for (u32 i=0;i<64;i++) buffer[i]=0x36^(i<32 ? key[i] : 0);
    copy(buffer+64,data,n);
    hash256(buffer,64+n,buffer+64);
    for (u32 i=0;i<64;i++) buffer[i]^=0x36^0x5c;
    hash256(buffer,96,out);
    erase(buffer,sizeof(buffer));
}
static int agree(struct group_key *slot,const u8 *secret,const u8 *host,u8 *pub) {
    static const u8 base[32]={9},zero[32]={0};
    static const u8 label[]="POSITRON Wi-Fi group v1";
    u8 shared[32],prk[32],info[sizeof(label)+88];
    x25519(pub,secret,base);
    x25519(shared,secret,host);
    if (key_equal(shared,zero,32)) return 0;
    mac256(prk,zero,shared,32);
    erase(shared,sizeof(shared));
    copy(info,label,sizeof(label)-1);
    copy(info+sizeof(label)-1,slot->name,24);
    copy(info+sizeof(label)+23,host,32);
    copy(info+sizeof(label)+55,pub,32);
    info[sizeof(info)-1]=1;
    mac256(slot->pmk,prk,info,sizeof(info));
    erase(prk,sizeof(prk));
    return 1;
}
static void enroll(struct service *api) {
    u32 board=0;
    u64 base=locate(api,&board);
    (void)sync; (void)flush; (void)command; (void)faults;
    if (board!=1 || !base) return;
    u64 image=(u64)api->hardware-0x2dc9b8;
    const struct boot_info *s=(const void *)(image+0x120f0);
    if (s->image_size<0x2f9000+440*4096) return;
    struct group_key *slot=(void *)(base+PAIR_SLOT*4096);
    erase(slot,sizeof(*slot));
    if (!offer[0]) {
        response[0]=2;
        return;
    }
    hash256=(void *)(image+0x81a0);
    u8 secret[32],host[32];
    for (u32 i=0;i<24;i++) slot->name[i]=offer[i];
    for (u32 i=0;i<32;i++) host[i]=offer[24+i];
    if (random32(secret) && agree(slot,secret,host,response+1)) {
        slot->clock=api->clock;
        slot->since=ticks();
        response[0]=1;
    } else erase(slot,sizeof(*slot));
    erase(secret,sizeof(secret));
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { enroll(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (n!=38 || size<sizeof(response)) return -1;
    copy(dst,response,sizeof(response));
    return sizeof(response);
}
