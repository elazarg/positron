/* The time event protects association only. Once the peer and both
 * firmware keys are confirmed, tell the MAC to keep the station up.
 * Linux v6.12 iwlwifi mvm/mac-ctxt.c and fw/api/{mac,rx}.h. */
static struct {
    u32 period, sent, acknowledged, interval_ended, tx_at_end;
} association;
static struct { u64 dtim_tsf; u32 arrival, dtim_time; } timing;
/* Queue metadata only. Never retain a packet, address or key here. */
static struct {
    u32 beacons, completions, successes, retries, queue_index, status, ssn;
    u32 unconfirmed, repeated;
} traffic;

/* A zero status or an exhausted retry limit is not delivery. Only the
 * library can repeat every application request without publishing twice.
 * Always require the exact queue and next sequence to reuse a descriptor. */
static int unconfirmed(void) {
    return association.acknowledged && link_test.tx_done>4 &&
        traffic.completions==link_test.tx_done &&
        (!traffic.status || (RETRY_LIBRARY && traffic.status==0x83)) &&
        traffic.queue_index==((link_test.tx_done-1)&255) &&
        (traffic.ssn&255)==(link_test.tx_done&255);
}

static void beacon_time(const volatile u8 *m,u32 tim,u32 arrival) {
    /* Both the group beacon interval (100 TU) and the TIM element were
     * checked before committing a timestamp from this same beacon. */
    u32 delta=m[tim]*100u*1024;
    u64 tsf=0;
    for (u32 i=0;i<8;i++) tsf|=(u64)m[24+i]<<(8*i);
    timing.dtim_tsf=tsf+delta;
    timing.arrival=arrival; /* RX v1 GP2 on air rise */
    timing.dtim_time=arrival+delta;
    association.period=m[tim+1];
}

static void mark_associated(volatile u32 *b) {
    b[1]=2; /* FW_CTXT_ACTION_MODIFY */
    b[13]=1<<2;
    b[25]=1;
    b[26]=timing.dtim_time;
    b[27]=timing.dtim_tsf;
    b[28]=timing.dtim_tsf>>32;
    b[31]=100*association.period;
    b[34]=link_test.aid;
    b[35]=timing.arrival;
}
