/* Why the firmware stopped. The file names both error tables for its
 * selected image. Then the receive ring's indexes, two program counters,
 * a power word and the scheduler's mode. */
static void why(u32 *out) {
    static const u32 table[2]={(POS_VERSION==35 || PAGED) ? 0x00813a30 : 0x0046f3e0,0x008800c4}, more[8]={
        0xa080c0,0xa08180,0xa09808,0xa08080,0xa05c18,0xa05c1c,0xa03440,0xa02da8};
    for (u32 k=0; k<2; k++) {
        csr[0x40c/4]=table[k];
        for (u32 i=0; i<12; i++) out[k*12+i]=csr[0x41c/4];
    }
    for (u32 i=0; i<8; i++) out[24+i]=prph(more[i]);
}
