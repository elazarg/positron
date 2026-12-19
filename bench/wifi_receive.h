/* The radio starts with eight buffers and accepts replenishment in
 * groups of eight. Keep a second group posted while draining the first.
 * The first eight pages of the cached file are idle after runtime ALIVE.
 * They are disjoint from paging and restored from the verified bundle
 * only after a positive stop. */
enum { RX_GROUP=8, RX_BUFFERS=16, RX_SPARE=16 };
_Static_assert(RX_SPARE+RX_GROUP<=DATA && RX_BUFFERS==2*RX_GROUP,"RX layout");

static volatile u32 *rx_buffer(u32 slot) {
    return (void *)p[slot<4 ? 11+slot : slot<8 ? EXTRA+slot-4 : RX_SPARE+slot-8];
}
static int extend_receive(void) {
    u32 start=first_page()+65;
    if (!workspace.verified || !paging.mapped || csr[0x1c80/4]!=8) return 0;
    for (u32 j=0;j<RX_GROUP;j++) if (p[6][start+j] || p[8][8+j]) return 0;
    for (u32 j=0;j<RX_GROUP;j++) {
        volatile u64 *page=p[RX_SPARE+j];
        for (u32 k=0;k<512;k++) page[k]=0;
        p[6][start+j]=(u64)page|3;
        p[8][8+j]=((bus(0)&~0x1fffffull)+4096*(start+j))|(9+j);
    }
    sync(p[RX_SPARE],4096*RX_GROUP);
    sync(p[6],4096);
    sync(p[8]+8,64);
    csr[0x1c80/4]=RX_BUFFERS;
    return 1;
}
static void restore_receive(void) {
    volatile u8 *dst=(void *)p[RX_SPARE];
    for (u32 i=0;i<4096*RX_GROUP;i++) dst[i]=original[i];
    sync(dst,4096*RX_GROUP);
}
static int rx_available(u32 consumed,u32 closed) {
    u32 available=(closed-consumed)&511;
    return closed>=512 || available>RX_BUFFERS-(consumed&7) ? -1 : (int)available;
}
static void replenish(u32 consumed) {
    u32 first=(consumed-RX_GROUP)&15, next=(consumed+RX_GROUP)&511;
    for (u32 j=0;j<RX_GROUP;j++) {
        volatile u32 *buf=rx_buffer(first+j);
        for (u32 k=0;k<1024;k+=16) buf[k]=0;
        p[8][next+j]=p[8][first+j];
    }
    sync(p[8]+next,64);
    csr[0x1c80/4]=(next+RX_GROUP)&511;
}
