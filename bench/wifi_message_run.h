/* Finish and stop locally even if the peer or the Bluetooth link goes away. */
static int exchange_message(u64 start) {
    const struct group_key *slot=(const void *)p[PAIR_SLOT];
    if (!wpa.fourth || wpa.error || link_test.tx_done!=4 || link_test.tx_status!=1 ||
        wpa.pair_status!=1 || wpa.group_status!=1 || !random32(challenge_data.request+8))
        return 22;
    sign_message(slot->pmk);
    /* The owner opens the port asynchronously after message four. */
    wait_ticks(20*tick);
    if (!phy_ready() || link_test.ended || ticks()-start>750*tick) return 23;
    join_descriptor(5);
    link_test.tx=5;
    link_test.tx_status=0;
    message.sent=MESSAGE_BYTES;
    u64 sent=ticks();
    csr[0x460/4]=(5u<<8)|5;
    int rc=phy_receive(0);
    message.elapsed_us=(ticks()-sent)*1000/tick;
    if (rc || link_test.tx_status!=1) return rc ? rc : 13;
    return message.verified ? 0 : 24;
}
