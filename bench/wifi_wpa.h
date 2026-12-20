/* One WPA2-PSK handshake on the private group. No application port.
 * Only counters, completion codes and booleans leave this trial. */
#include "wifi_rsn.h"
static struct {
    u32 ready, data_seen, first, second, third, fourth, mic, wrapped;
    u32 pair_status, group_status, error, cleared, reply_bytes, info, wait, duplicates;
} wpa;
static struct {
    u8 anonce[32], snonce[32], replay[8], ptk[48], gtk[16], index;
    u8 ap_rsn[22], ap_len, ext[18], ext_len, version, received[384];
} handshake;
static const u8 llc[8]={170,170,3,0,0,0,0x88,0x8e};
static u32 net16(const u8 *b) { return b[0]*256+b[1]; }

static int paired(void) {
    const struct group_key *slot=(const void *)p[PAIR_SLOT];
    if (!slot->since || slot->clock!=tick || ticks()-slot->since>3600000ull*tick ||
        !key_equal(network,slot->name,24) || !have_aes()) return 0;
    return random32(handshake.snonce);
}
static void eap_mic(u8 *m,u32 n) {
    u8 digest[20];
    erase(m+81,16);
    hmac1(digest,handshake.ptk,16,m,n);
    copy(m+81,digest,16);
    erase(digest,sizeof(digest));
}
static int increased(const u8 *current,const u8 *prior) {
    for (u32 i=0;i<8;i++) if (current[i]!=prior[i]) return current[i]>prior[i];
    return 0;
}
static int group_key_data(u8 *data,u32 n) {
    /* Require the same RSN and optional RSNXE as the matching beacon.
     * After those accept only the group key KDE and its padding. */
    u32 len=handshake.ap_len, extra=handshake.ext_len;
    if ((len!=20 && len!=22) || extra>sizeof(handshake.ext) || n<len+extra+24) return 10;
    if (!key_equal(data,handshake.ap_rsn,len)) return 7;
    if (extra && !key_equal(data+len,handshake.ext,extra)) return 15;
    len+=extra;
    const u8 *k=data+len;
    static const u8 kde[]={221,22,0,15,172,1};
    if (!key_equal(k,kde,6)) return k[0]==244 ? 15 : 11;
    if ((k[6]&~7) || !(k[6]&3) || k[7]) return 12;
    if (n>len+24) {
        if (k[24]!=221 || n>len+31) return 13;
        for (u32 i=25;i<n-len;i++) if (k[i]) return 14;
    }
    copy(handshake.gtk,k+8,16);
    handshake.index=k[6]&3;
    return 0;
}
static int key_message(u8 *m,u32 len,const u8 *pmk) {
    static const u8 zero[32]={0};
    if (len<99 || len>sizeof(handshake.received) || (m[0]!=1 && m[0]!=2) ||
        m[1]!=3 || net16(m+2)!=len-4 || m[4]!=2 || net16(m+7)!=16 ||
        net16(m+97)!=len-99 || key_equal(m+17,zero,32)) return 1;
    u32 info=net16(m+5);
    wpa.info=info;
    if (info==0x008a) {
        if (wpa.first) {
#if CURRENT_STATION
            /* This queue has room for one exchange. Another offer before
             * confirmation must start a fresh association after shutdown.
             * Never replace installed keys or mix replies across attempts. */
            if (!wpa.third) {
                if (!key_equal(m+81,zero,16)) return 2;
                if (m[0]!=handshake.version || !key_equal(handshake.replay,m+9,8) ||
                    !key_equal(handshake.anonce,m+17,32)) return 16;
            }
#endif
            wpa.duplicates++;
            return 0;
        }
        if (link_test.tx!=2 || !key_equal(m+81,zero,16)) return 2;
        handshake.version=m[0];
        copy(handshake.replay,m+9,8);
        copy(handshake.anonce,m+17,32);
        derive_ptk(handshake.ptk,pmk,owner,local,handshake.anonce,handshake.snonce);
        wpa.first=1;
        return 0;
    }
    if (info!=0x13ca || !wpa.first || !wpa.second || link_test.tx<3 ||
        m[0]!=handshake.version || !key_equal(handshake.anonce,m+17,32)) return 3;
    if (wpa.third) { wpa.duplicates++; return 0; }
    if (!increased(m+9,handshake.replay)) return 4;
    u8 expected[16];
    copy(expected,m+81,16);
    eap_mic(m,len);
    if (!key_equal(expected,m+81,16)) return 5;
    wpa.mic=1;
    if (!unwrap(m+99,len-99,handshake.ptk+16)) return 6;
    wpa.wrapped=1;
    if (!key_equal(m+65,zero,8)) return 9;
    int error=group_key_data(m+107,len-107);
    if (error) return error;
    copy(handshake.replay,m+9,8);
    wpa.third=1;
    return 0;
}

static void receive_key(const volatile u8 *m,u32 len) {
    if (!wpa.ready || wpa.error || link_test.assoc!=1 || (m[1]&0xc7)!=2 ||
        (m[0]!=8 && m[0]!=0x88) || !same_bytes(m+16,owner,6)) return;
    wpa.data_seen=1;
    u32 hdr=m[0]==0x88 ? 26 : 24;
    if (len<hdr+12 || !same_bytes(m+hdr,llc,8)) return;
    link_test.eapol=1;
    const volatile u8 *eap=m+hdr+8;
    u32 n=4+256*eap[2]+eap[3];
    if (eap[1]!=3) return;
    if (n>sizeof(handshake.received) || n>len-hdr-8) { wpa.error=8; return; }
    for (u32 i=0;i<n;i++) handshake.received[i]=eap[i];
    const struct group_key *slot=(const void *)p[PAIR_SLOT];
    wpa.error=key_message(handshake.received,n,slot->pmk);
    erase(handshake.received,sizeof(handshake.received));
}
/* The caller has already checked the preceding message. */
static u32 key_body(u8 *b,u32 step) {
    copy(b,llc,8);
    u8 *m=b+8;
    u32 n=step==3 ? sizeof(rsn_ie) : 0;
    erase(m,99+n);
    m[0]=handshake.version;
    m[1]=3;
    m[3]=95+n;
    m[4]=2;
    m[5]=step==3 ? 1 : 3;
    m[6]=10;
    copy(m+9,handshake.replay,8);
    if (step==3) {
        copy(m+17,handshake.snonce,32);
        m[98]=n;
        copy(m+99,rsn_ie,n);
    }
    eap_mic(m,99+n);
    return 107+n;
}
/* The installed API 46 image specifies ADD_STA_KEY v1. Its 64-byte
 * request has station 0, distinct pairwise and group slots, and a
 * zero initial receive counter (required above for this fresh group). */
static void install_key(volatile u32 *b,u32 group) {
    for (u32 i=0;i<16;i++) b[i]=0;
    u32 flags=10|(group ? 0x4000u|((u32)handshake.index<<8) : 0);
    b[0]=(flags<<16)|(group<<8);
    const u8 *key=group ? handshake.gtk : handshake.ptk+32;
    for (u32 i=0;i<16;i++) ((volatile u8 *)(b+1))[i]=key[i];
}
