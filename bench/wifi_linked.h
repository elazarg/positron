/* One association and one stop. Each completed object has a fresh
 * challenge and receipt. A failure leaves the partial counts visible. */
static struct {
    u32 completed, reads, writes, polls, timeouts, rejected, duplicates, elapsed_us;
    struct { u32 message_us, down_us, up_us; } times[OBJECTS];
} series;
_Static_assert(sizeof(series)==128,"one report page");

static void next_object(void) {
    /* Reset object-local state only. RX and TX packet numbers belong to
     * the association, as do both descriptor cursors. */
    u64 pn=object.pn;
    clear_transfer();
    object.pn=pn;
    erase(&transfer,sizeof(transfer));
    erase(&message,sizeof(message));
    erase(&challenge_data,sizeof(challenge_data));
}

static int linked_transfers(u64 start) {
    u64 then=ticks();
    int rc=0;
    for (u32 i=0;i<OBJECTS;i++) {
        if (link_test.tx!=link_test.tx_done || link_test.tx+28>SEND_LIMIT) return 29;
        if (i) next_object();
        /* Deliberately leave a quiet interval between the two halves. */
        if (i==OBJECTS/2) wait_ticks(100*tick);
        challenge_step=link_test.tx+1;
        rc=exchange_message(start);
        if (rc) break;
        link_test.stage=8;
        transfer.error=rc=round_trip(start);
        series.reads+=transfer.reads;
        series.writes+=transfer.writes;
        series.polls+=transfer.polls;
        series.timeouts+=transfer.timeouts;
        series.rejected+=transfer.rejected;
        series.duplicates+=transfer.duplicates;
        if (rc) break;
        series.times[i].message_us=message.elapsed_us;
        series.times[i].down_us=transfer.down_us;
        series.times[i].up_us=transfer.up_us;
        series.completed++;
    }
    series.elapsed_us=(ticks()-then)*1000/tick;
    if (!rc) link_test.stage=10;
    return rc;
}
