/* Intel 9560 at 00:14.3, for a program that inherits the tables.
 * Wake it, start a firmware-loader transfer and put it back in reset.
 * The registers and their order follow Linux v6.12 iwlwifi. Interrupts
 * stay masked and every wait is bounded. */
enum { HW=0, INTA=2, MASK=3, FH=4, RESET=8, GP=9, SRAM=0x404000 };
static volatile u32 *csr;
static u64 tick; /* per millisecond */

/* The record and the fixed path from the root to the one leaf that
 * lets the radio reach its page, exactly as the first program left it. */
static volatile u64 *adopt(struct owner *o,volatile u64 (*p)[512]) {
    u64 start=(u64)p, page=(u64)p[7];
    if (o->magic!=MAGIC || o->state!=HELD || o->requester!=WIFI || o->device ||
        o->root!=start || o->page!=page || *(volatile u64 *)(vtd+8)!=start ||
        p[0][0]!=((u64)p[2]|1) || p[2][WIFI*2]!=((u64)p[3]|1)) return 0;
    for (u32 i=0; i<4; i++)
        if (p[3+i][(page>>(39-9*i))&511]!=((u64)p[4+i]|3)) return 0;
    return &p[6][(page>>12)&511];
}
/* The decoded register window of the surveyed radio, or nonzero. */
static int radio(struct service *api) {
    u32 bar=api->config(0x310);
    if ((bar&0x3fff)!=4 || api->config(0x314) || bar<0x80000000 || bar>=0xfec00000 ||
        (api->config(0x304)&6)!=6) return -1;
    csr=(void *)(u64)(bar&~15u);
    return csr[0x28/4]!=0x312;
}
/* Take the device from the management engine's handshake. */
static int ready(void) {
    for (u32 i=0; i<300; i++) {
        csr[HW]|=0x00400000;
        if (!wait(csr,0x00400000,0x00400000,tick/20)) return 0;
        csr[0x250/4]|=1u<<31;
        csr[HW]|=0x08000000;
        wait_ticks(tick/2);
    }
    return -1;
}
/* Reset, power the MAC and take access to its internal bus. Returns
 * the failing step or zero. */
static u32 wake(void) {
    static const u32 set[]={0x88,32, 0x100,0x00800000, 0x240,0xffff0000,
                            0,0x00080000, 0x3c,2, 0x24,4};
    if (ready()) return 1;
    csr[RESET]|=0x80;
    wait_ticks(6*tick);
    if (ready()) return 2;
    for (u32 i=0; i<12; i+=2) csr[set[i]/4]|=set[i+1];
    if (wait(csr+GP,1,1,25*tick)) return 3;
    csr[MASK]=0;
    csr[GP]|=8;
    wait_ticks(tick/500);
    if (wait(csr+GP,0x11,1,15*tick)) return 4;
    csr[0x444/4]=0x05c00|3u<<24; /* report causes in the legacy registers */
    csr[0x44c/4]=1u<<24;
    return 0;
}
/* Start the loader copying one page from a bus address into device
 * RAM. Bit 0 of the DMA status register reports the end. */
static void begin(u64 bus) {
    csr[INTA]=~0u;
    csr[FH]=~0u;
    csr[0x1e20/4]=0;
    csr[0x19c8/4]=SRAM;
    csr[0x1948/4]=(u32)bus;
    csr[0x194c/4]=(u32)(bus>>32)<<28|4096;
    csr[0x1e28/4]=0x101003;
    csr[0x1e20/4]=0x80100000;
}
/* Stop its DMA and reset it. Zero when the device confirmed the stop. */
static int quiet(void) {
    csr[RESET]|=0x200;
    int r=wait(csr+RESET,0x100,0x100,tick) || csr[RESET]==~0u;
    csr[RESET]|=0x80;
    wait_ticks(6*tick);
    csr[GP]&=~12u;
    return r;
}
