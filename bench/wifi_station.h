/* One unassociated managed station. No peer, traffic queue or frame.
 * Linux v6.12 iwlwifi fw/api/{context,phy-ctxt,mac,binding}.h.
 * The pinned file advertises command versions 2, 4, 1 and capability
 * 48 (eight-byte channel info), without 39 (CDB binding). */
#if !JOIN
static struct {
    u32 stage, sent, replies, error, faults, cause, elapsed_us;
    u32 bound, unbound, last, lmac_error, umac_error;
} station;
#endif

/* Add PHY 0, MAC 0, binding 0. Release them in reverse order. */
static u32 station_command(volatile u32 *b,u32 n,u32 *size) {
    u32 add=n<19, kind=add ? n : 37-n;
    *size=kind==16 ? 40 : kind==17 ? 148 : 24;
    for (u32 i=0;i<*size/4;i++) b[i]=0;
    b[1]=add ? 1 : 3;
    if (kind==16) {
        b[4]=1; /* channel 1, 20 MHz */
        b[5]=1; /* 2.4 GHz */
        b[6]=3;
        b[7]=(3<<1)|(2<<10)|(2<<12);
        return 8;
    }
    if (kind==17) {
        if (add) {
            b[2]=5; /* BSS station, is_assoc and AID remain zero */
            u64 stamp=ticks();
            b[4]=2|(u32)stamp<<8; /* temporary local unicast address */
            b[5]=(stamp>>24)&0xffff;
            b[6]=0xffffffff;
            b[7]=0xffff;
            b[8]=15;
            b[9]=0x15;
            b[13]=(1<<6)|(1<<2);
            for (u32 ac=0;ac<4;ac++) {
                b[15+2*ac]=15|(1023<<16);
                b[16+2*ac]=3|(1u<<(8+ac));
            }
            b[33]=1; /* listen interval */
        }
        return 0x28;
    }
    b[2]=add ? 0 : 0xffffffff;
    b[3]=b[4]=0xffffffff;
    return 0x2b;
}

/* A binding reply has a separate firmware status. A matching sequence
 * number alone says nothing about whether the binding was installed. */
#if !JOIN
static int binding_reply(u32 reply,const volatile u32 *data,u32 bytes) {
    if (bytes!=4 || data[0]) return 0;
    if (reply==0x12002b) station.bound=1;
    else if (reply==0x13002b) station.unbound=1;
    else return 0;
    return 1;
}
#endif
