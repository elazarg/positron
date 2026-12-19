/* Only for the measured generation 13 dashboard. After its last
 * retained byte, fourteen whole scratch pages remain before the end.
 * Map these in the unused half of the existing leaf table. */
enum { EXTRA=1009-48, KW=4, CMD=5, TFD=6, COUNT=14 };
_Static_assert(440*4096+3*616*314*4+5504+83 <= (EXTRA+48)*4096 &&
               EXTRA+48+COUNT==1023 && TFD+8==COUNT,"dashboard boundary");
#if RESIDENT
enum { TX_TAIL=438-48 };
static u32 tx_page(u32 index) {
    return index<224 ? EXTRA+TFD+1+index/32 : TX_TAIL;
}
#endif
static u64 bus(u32 slot) {
    u64 first=(u64)p[7];
    u32 index=(first&(1ull<<20)) ? 16 : 480;
    return (first&~0x1fffffull)+4096*(index+slot);
}
/* The radio writes back into the command page it reads. The unit
 * refused that write while the page was read-only. */
static u64 mapping(u32 slot) {
    return (u64)p[EXTRA+slot]|(slot<=CMD ? 3 : 1);
}
static int space(struct service *api) {
    const struct boot_info *s=(const void *)((u64)api->hardware-0x2dc9b8+0x120f0);
    return s->image_size>=0x2f9000+1023*4096 && !(((u64)p[7]^(u64)p[14])>>21);
}
