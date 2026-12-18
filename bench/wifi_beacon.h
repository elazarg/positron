/* One passive interval on the selected peer's fixed channel. Only a
 * matched beacon and the firmware completion status leave the radio trial.
 * The signed release replaces this marker with a salt and a SHA-256 digest. */
#if DIRECT
enum { CHANNEL=1 };
static volatile u8 target[48]="POSITRON-CH01-RECEIVE-ONLY";
#else
enum { CHANNEL=36 };
static volatile u8 target[48]="POSITRON-CH36-RECEIVE-ONLY";
#endif
static void (*beacon_hash)(const u8 *,u32,u8 *);
static struct {
    u32 stage, error, faults, cause, complete, matched, interval, elapsed_us;
    u32 ack, lmac_error, umac_error, delivery;
} beacon;

static int can_listen(void) {
    /* Require world defaults, 20 MHz, valid, no radar. Always passive,
     * including on channels where active scanning is permitted. */
    return profile.stage==3 && !profile.faults && !profile.error &&
        profile.country==0x3030 && profile.source==7 && profile.count==51 &&
#if DIRECT
        (profile.valid_24&1) && (profile.channel_1&0x111)==0x101;
#else
        (profile.channel_36&0x119)==0x101;
#endif
}

/* The 9000 family uses the single-MAC config v1 even though the image
 * advertises config v2. The request uses v8 and 52 channel slots.
 * Only the first slot is used. No probe template, SSID, passive-to-active
 * conversion, cached channel additions or recurring schedule. */
static u32 passive_command(volatile u32 *body,u32 n) {
    enum { CONFIG=36+52, TAIL=52+52*8, PASSIVE_SIZE=TAIL+12+16+512+20*34, DWELL=220 };
    u32 size=n==16 ? CONFIG : PASSIVE_SIZE;
    for (u32 i=0;i<size/4;i++) body[i]=0;
    if (n==16) {
        /* Activate, forbid hub requests, set both chain masks, times, rates
         * and channel flags, clear fragmentation, one channel. */
        body[0]=0x04026b05;
        body[1]=body[2]=3;
        body[3]=0x0fff0fff;
        body[6]=10|(DWELL<<8)|(44u<<16)|(90u<<24);
        body[9]=CHANNEL;
    } else {
        body[2]=6;              /* out-of-channel priority */
        body[3]=(1u<<3)|(1u<<2); /* PASSIVE and PASS_ALL */
        body[4]=10|(2u<<24);    /* default timings, adaptive dwell off */
        body[5]=10|(300u<<16);
        body[10]=6;             /* priority */
        body[11]=DWELL;
        body[12]=1u<<8;         /* one channel */
        body[14]=CHANNEL|(1u<<8); /* one iteration */
        body[TAIL/4]=1u<<16;    /* run once */
    }
    return size;
}

/* Intel 9000-family MPDU descriptor v1. Read the management header
 * and interval only. No information elements are needed. */
static void match_beacon(const volatile u32 *d,u32 bytes) {
    /* Progress bits only. Keep no per-frame log or list of other senders. */
    beacon.delivery|=1;
    if (bytes<48+36) return;
    u32 length=d[0]&65535;
    if (length<36 || length>bytes-48 || (d[0]>>24&0x20)) return;
    beacon.delivery|=2;
    if ((d[3]&3)!=3 || (d[8]>>16&255)!=CHANNEL) return;
    beacon.delivery|=4;
    const volatile u8 *m=(const volatile u8 *)(d+12);
    if (m[0]!=0x80 || (m[1]&0x47) || (m[10]&1)) return;
    u8 input[22], digest[32];
    u32 any=0, diff=0;
    for (u32 i=0;i<16;i++) input[i]=target[i];
    for (u32 i=0;i<6;i++) {
        u8 a=m[10+i];
        if (m[4+i]!=255 || a!=m[16+i]) return;
        any|=a;
        input[16+i]=a;
    }
    u32 interval=m[32]|m[33]<<8;
    if (!any || !interval) return;
    beacon.delivery|=8;
    beacon_hash(input,sizeof(input),digest);
    for (u32 i=0;i<32;i++) diff|=digest[i]^target[16+i];
    if (!diff) {
        beacon.matched++;
        beacon.interval=interval;
    }
}

static int beacon_event(u32 h,const volatile u32 *data,u32 bytes) {
    if ((h&0xfeff)==0xc1) {
        if (!beacon.complete) match_beacon(data,bytes);
        return 1;
    }
    if (!(h>>31) || bytes!=16 || data[0] || beacon.complete) return 0;
    beacon.complete=data[1]>>16&255;
    return beacon.complete==1;
}

/* Only after the device acknowledged its stop. */
static void clear_receive(void) {
    for (u32 slot=0;slot<8;slot++)
        for (u32 j=0;j<512;j++) p[slot<4 ? 11+slot : EXTRA+slot-4][j]=0;
}
