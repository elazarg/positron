/* Runtime radio policy. The pinned firmware advertises API bit 9,
 * capability 67 (BT MPLUT), and no capability 89 (MCC response v4).
 * GET_CURRENT asks for the firmware's profile without supplying a location.
 * No command here selects a channel. */
static struct {
    u32 stage, replies, error, faults, last, length, status, country, source;
    u32 count, valid_24, channel_36;
#if DIRECT || STATION || AUX_QUEUE || JOIN
    u32 channel_1;
#endif
} profile;

static int profile_reply(const volatile u32 *data,u32 bytes) {
    profile.length=bytes;
    if (bytes<16) return 0;
    profile.status=data[0];
    profile.country=data[1]&0xffff;
    profile.source=data[1]>>24;
    u32 count=profile.count=data[3];
    /* The two pre-6 GHz NVM lists both start with 1..14, 36. */
    if ((count!=39 && count!=51) || bytes!=16+4*count) return 0;
    for (u32 i=0;i<14;i++)
        if (data[4+i]&1) profile.valid_24|=1u<<i;
    profile.channel_36=data[4+14];
#if DIRECT || STATION || AUX_QUEUE || JOIN
    profile.channel_1=data[4];
#endif
    return profile.status<=1;
}

#if BEACON || STATION || AUX_QUEUE || JOIN
/* Only after the device acknowledged its stop. */
static void clear_receive(void) {
    for (u32 slot=0;slot<8;slot++)
        for (u32 j=0;j<512;j++) p[slot<4 ? 11+slot : EXTRA+slot-4][j]=0;
}
#endif
