/* Firmware-managed auxiliary transmit queue. No frame descriptors.
 * Queue zero uses only entries 0..20 of the first descriptor page.
 * Give queue one the next seven zero pages and a read-only alias
 * of the paging pad to complete its 256-entry ring. */
#if !JOIN
static struct {
    u32 stage, sent, replies, error, faults, cause, elapsed_us, last;
    u32 initial, enabled, disabled, read, write, enable_echo, disable_echo;
    u32 added, lmac_error, umac_error, remove_bytes, remove_word;
} aux;
#endif

static int aux_space(void) {
    u32 last=bus(COUNT)>>12&511;
    if (p[6][last] || p[6][first_page()+64]!=((u64)p[PAD]|1)) return 0;
    for (u32 k=TFD+1;k<COUNT;k++) {
        if (p[6][bus(k)>>12&511]!=mapping(k)) return 0;
        for (u32 j=0;j<512;j++) if (p[EXTRA+k][j]) return 0;
    }
    for (u32 j=0;j<512;j++) if (p[PAD][j]) return 0;
#if RESIDENT
    /* The last 32 slots require a distinct page. Leave the paging pad
     * untouched and give the device read-only access to scratch 438. */
    for (u32 j=0;j<512;j++) p[TX_TAIL][j]=0;
    sync(p[TX_TAIL],4096);
    p[6][last]=(u64)p[TX_TAIL]|1;
#else
    p[6][last]=(u64)p[PAD]|1;
#endif
    sync(p[6],4096);
    return 1;
}

/* Linux v6.12 iwlwifi mvm/fw.c and mvm/sta.c. This chip has
 * DQA with legacy descriptors, ADD_STA v10 and STA_TYPE. */
static u32 aux_command(volatile u32 *b,u32 n,u32 *size) {
    if (n==16 || n==20) {
        *size=4;
        b[0]=n==20;
        return n==16 ? 0x500 : 0x19; /* DQA on queue zero, remove station 1 */
    }
    if (n==18) {
        *size=48;
        for (u32 i=0;i<12;i++) b[i]=0;
        b[0]=0xffff0000; /* no traffic IDs enabled */
        b[1]=4; /* auxiliary MAC */
        b[4]=1; /* station 1, leaving 0 for the future peer */
        b[8]=3u<<24; /* auxiliary activity */
        b[10]=2; /* queue 1 */
        return 0x18;
    }
    *size=12;
    b[0]=0x01080100; /* queue, TID, station, token */
    b[1]=n==17 ? 0x40050001 : 0; /* window 64, FIFO 5, no aggregation */
    b[2]=0;
    return 0x1d;
}

#if !JOIN
static int aux_reply(u32 h,const volatile u32 *data,u32 bytes) {
    if (h==0x100500) return bytes==0;
    if (h==0x140019) {
        aux.remove_bytes=bytes;
        if (bytes!=4) return 0;
        aux.remove_word=data[0];
        return 1; /* Linux checks command completion only. */
    }
    if (bytes!=4) return 0;
    if (h==0x11001d) return (aux.enable_echo=data[0])==0x01080100;
    if (h==0x13001d) return (aux.disable_echo=data[0])==0x01080100;
    return h==0x120018 && (aux.added=data[0])==1;
}
#endif
