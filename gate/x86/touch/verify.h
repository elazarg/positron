/* RFC 8017 §§8.2.2 and 9.2. One public format, RSA-2048, e=65537,
 * SHA-256. Compare the entire encoded message, including all padding.
 * Operands and execution time are public. No private operation here. */
extern u8 modulus[257];
typedef struct { u32 limb[64]; } integer;
static void decode(integer *dst, const u8 *p) {
    for (u32 i=0; i<64; i++) dst->limb[i] = __builtin_bswap32(number(p+252-i*4));
}
static int smaller(const integer *a, const integer *b) {
    for (int i=63; i>=0; i--)
        if (a->limb[i]!=b->limb[i]) return a->limb[i]<b->limb[i];
    return 0;
}
static void addmod(integer *a, const integer *b, const integer *m) {
    u64 carry=0;
    for (u32 i=0; i<64; i++) {
        carry += (u64)a->limb[i]+b->limb[i];
        a->limb[i] = carry;
        carry >>= 32;
    }
    if (!carry && smaller(a,m)) return;
    u64 borrow=0;
    for (u32 i=0; i<64; i++) {
        u64 v = (u64)a->limb[i]-m->limb[i]-borrow;
        a->limb[i] = v;
        borrow = v>>63;
    }
}
static void multiply(integer *a, const integer *b, const integer *m) {
    integer v;
    for (u32 i=0; i<64; i++) v.limb[i]=0;
    for (int i=2047; i>=0; i--) {
        addmod(&v,&v,m);
        if ((b->limb[i/32]>>(i%32))&1) addmod(&v,a,m);
    }
    copy((u8 *)a,(u8 *)&v,sizeof(v));
}
static int verified_release(const u8 *header) {
    static const u8 der[] = {0x30,0x31,0x30,0x0d,6,9,0x60,0x86,0x48,1,0x65,3,4,2,1,5,0,4,32};
    integer m,s,v;
    decode(&m,modulus);
    decode(&s,header+56);
    if (!smaller(&s,&m)) return 0;
    copy((u8 *)&v,(u8 *)&s,sizeof(s));
    for (u32 i=0; i<16; i++) multiply(&v,&v,&m);
    multiply(&v,&s,&m);
    u8 encoded[256];
    encoded[0]=encoded[204]=0;
    encoded[1]=1;
    for (u32 i=2; i<204; i++) encoded[i]=255;
    copy(encoded+205,der,sizeof(der));
    sha256(header,56,encoded+224);
    for (u32 i=0; i<256; i++) if (((u8 *)&v)[255-i]!=encoded[i]) return 0;
    return 1;
}
