static int finish_keys(u64 start) {
    for (u32 step=3;step<=4;step++) {
        /* An EAPOL message can arrive in the same buffer as a TX completion. */
        wpa.wait=step;
        int rc=phy_receive(0);
        wpa.wait=0;
        if (rc || wpa.error) return rc ? rc : 18;
        if (step==4) {
            if (!wpa.third || !wpa.mic || !wpa.wrapped) return 19;
            for (u32 i=25;i<=26;i++) {
                if (!phy_ready() || link_test.ended) return 20;
                u32 expected=phy_descriptor(i);
                csr[0x460/4]=i+1;
                rc=phy_receive(expected);
                if (rc) return rc;
            }
        }
        if (!phy_ready() || link_test.ended || ticks()-start>KEYS_BY_MS*tick ||
            (step==3 && !wpa.first) || (step==4 && (!wpa.pair_status || !wpa.group_status)))
            return 21;
        join_descriptor(step);
        link_test.tx=step;
        link_test.tx_status=0;
        if (step==3) wpa.second=1;
        csr[0x460/4]=(5u<<8)|step;
        rc=phy_receive(0);
        if (rc || link_test.tx_status!=1) return rc ? rc : 13;
        if (step==4) wpa.fourth=1;
    }
    return 0;
}
