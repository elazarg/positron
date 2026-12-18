/* Only the negotiated WPA2-PSK / CCMP suite, descriptor version 2.
 * HMAC-SHA1 is required for the WPA2 PRF and the truncated EAPOL MIC.
 * No host interface to these operations. All keys stay on this machine. */
#include "wifi_keys.h"
#include <wmmintrin.h>

static u32 rotate(u32 x,u32 n) { return (x<<n)|(x>>(32-n)); }
static void sha1_block(u32 *h,const u8 *data) {
    u32 a=h[0],b=h[1],c=h[2],d=h[3],e=h[4],w[16];
    for (u32 i=0;i<80;i++) {
        u32 j=i&15,f,k;
        if (i<16) {
            const u8 *p=data+4*i;
            w[j]=(u32)p[0]<<24|(u32)p[1]<<16|p[2]<<8|p[3];
        } else w[j]=rotate(w[(i-3)&15]^w[(i-8)&15]^w[(i-14)&15]^w[j],1);
        if (i<20) { f=(b&c)|(~b&d); k=0x5a827999; }
        else if (i<40) { f=b^c^d; k=0x6ed9eba1; }
        else if (i<60) { f=(b&c)|(c&d)|(b&d); k=0x8f1bbcdc; }
        else { f=b^c^d; k=0xca62c1d6; }
        u32 next=rotate(a,5)+f+e+k+w[j];
        e=d; d=c; c=rotate(b,30); b=a; a=next;
    }
    h[0]+=a; h[1]+=b; h[2]+=c; h[3]+=d; h[4]+=e;
    erase(w,sizeof(w));
}
/* One 64-byte HMAC pad followed by at most 384 bytes. */
static void sha1_pad(u8 *out,const u8 *pad,const u8 *data,u32 n) {
    u32 h[]={0x67452301,0xefcdab89,0x98badcfe,0x10325476,0xc3d2e1f0};
    u32 bits=(64+n)*8;
    u8 tail[128];
    sha1_block(h,pad);
    while (n>=64) { sha1_block(h,data); data+=64; n-=64; }
    u32 end=n<56 ? 64 : 128;
    erase(tail,sizeof(tail));
    copy(tail,data,n);
    tail[n]=128;
    tail[end-2]=bits>>8;
    tail[end-1]=bits;
    for (u32 i=0;i<end;i+=64) sha1_block(h,tail+i);
    for (u32 i=0;i<20;i++) out[i]=h[i/4]>>(24-8*(i%4));
    erase(h,sizeof(h)); erase(tail,sizeof(tail));
}
static void hmac1(u8 *out,const u8 *key,u32 len,const u8 *data,u32 size) {
    u8 pad[64];
    for (u32 i=0;i<64;i++) pad[i]=0x36^(i<len ? key[i] : 0);
    sha1_pad(out,pad,data,size);
    for (u32 i=0;i<64;i++) pad[i]^=0x36^0x5c;
    sha1_pad(out,pad,out,20);
    erase(pad,sizeof(pad));
}
static void ordered(u8 *dst,const u8 *a,const u8 *b,u32 n) {
    u32 i=0;
    while (i<n && a[i]==b[i]) i++;
    if (i<n && a[i]>b[i]) { const u8 *tmp=a; a=b; b=tmp; }
    copy(dst,a,n); copy(dst+n,b,n);
}
static void derive_ptk(u8 *ptk,const u8 *pmk,const u8 *ap,const u8 *sta,
                       const u8 *anonce,const u8 *snonce) {
    static const u8 label[]="Pairwise key expansion";
    u8 input[sizeof(label)+76+1],hash[20];
    copy(input,label,sizeof(label));
    ordered(input+sizeof(label),ap,sta,6);
    ordered(input+sizeof(label)+12,anonce,snonce,32);
    for (u32 i=0;i<3;i++) {
        input[sizeof(input)-1]=i;
        hmac1(hash,pmk,32,input,sizeof(input));
        copy(ptk+20*i,hash,i==2 ? 8 : 20);
    }
    erase(hash,sizeof(hash));
    erase(input,sizeof(input));
}

static int have_aes(void) {
    u32 a,b,c,d;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(1),"c"(0));
#ifdef TOUCH_BOOT
    u64 cr0,cr4;
    __asm__ volatile("mov %%cr0,%0; mov %%cr4,%1":"=r"(cr0),"=r"(cr4));
    if ((cr0&12) || !(cr4&512)) return 0;
#endif
    return (c>>25)&1;
}

/* RFC 3394 unwrapping for the encrypted key data in message 3.
 * AES-NI avoids secret-indexed software lookup tables. */
__attribute__((target("sse2,aes"),noinline))
static int unwrap(u8 *data,u32 bytes,const u8 *kek) {
    if (bytes<24 || (bytes&7) || bytes>280) return 0;
    __m128i keys[11],r=_mm_loadu_si128((const __m128i *)kek);
    keys[0]=r;
#define NEXT_KEY(N,RC) do { \
    __m128i t=_mm_aeskeygenassist_si128(r,RC); \
    r=_mm_xor_si128(r,_mm_slli_si128(r,4)); \
    r=_mm_xor_si128(r,_mm_slli_si128(r,8)); \
    r=_mm_xor_si128(r,_mm_shuffle_epi32(t,255)); \
    keys[N]=_mm_aesimc_si128(r); \
} while (0)
    NEXT_KEY(1,1); NEXT_KEY(2,2); NEXT_KEY(3,4); NEXT_KEY(4,8);
    NEXT_KEY(5,16); NEXT_KEY(6,32); NEXT_KEY(7,64); NEXT_KEY(8,128);
    NEXT_KEY(9,27); NEXT_KEY(10,54);
#undef NEXT_KEY
    keys[10]=r;
    u32 n=bytes/8-1;
    u8 pair[16];
    for (u32 counter=6*n;counter;counter--) {
        u8 *part=data+8*(1+(counter-1)%n);
        copy(pair,data,8); copy(pair+8,part,8);
        pair[7]^=counter;
        __m128i y=_mm_xor_si128(_mm_loadu_si128((const __m128i *)pair),keys[10]);
        for (int i=9;i>0;i--) y=_mm_aesdec_si128(y,keys[i]);
        _mm_storeu_si128((__m128i *)pair,_mm_aesdeclast_si128(y,keys[0]));
        copy(data,pair,8); copy(part,pair+8,8);
    }
    erase(keys,sizeof(keys)); erase(pair,sizeof(pair));
    static const u8 iv[8]={166,166,166,166,166,166,166,166};
    return key_equal(iv,data,8);
}
