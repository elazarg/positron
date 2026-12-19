/* Reuse the loader page only after every command in the previous
 * submission completed. Each descriptor page has 32 entries. */
_Static_assert(TOTAL+OBJECT<=14*4096,"keep calibration and transfer separate");
#if WINDOW
_Static_assert(3*1280<=4096 && 60+40+76+PART<=1280,"three transmit buffers");
static u32 prepare_window(u32 step) {
    u32 count=1;
    /* Only consecutive missing parts. Each has its own packet number. */
    while (count<3 && step<SEND_END && object.index+1<PARTS &&
           !(transfer.up&(1u<<(object.index+1)))) {
        object.index++;
        join_descriptor(++step);
        transfer.writes++;
        count++;
    }
    transfer.batches++;
    if (count>transfer.largest) transfer.largest=count;
    return step;
}
#endif
static int transfer_send(u64 start,u32 kind,u32 index) {
    if (link_test.tx>=SEND_END || link_test.tx!=link_test.tx_done ||
#if RESIDENT
        (link_test.tx_status!=1 && !unconfirmed()) ||
#else
        link_test.tx_status!=1 ||
#endif
        !phy_ready() || link_test.ended ||
        ticks()-start>DATA_MS*tick) return 25;
    if (kind==BACK && (!transfer.checked || index>=PARTS)) return 26;
    object.kind=kind;
    object.index=index;
    object.receipt=0;
    if (kind==NEXT) {
        object.goal=next_window(transfer.down);
        transfer.reads++;
    } else if (kind==BACK) transfer.writes++;
    else transfer.polls++;
    u32 step=link_test.tx+1;
    join_descriptor(step);
#if WINDOW
    if (kind==BACK) step=prepare_window(step);
#endif
    link_test.tx=step;
    link_test.tx_status=0;
#if RESIDENT
    csr[0x460/4]=(5u<<8)|(step&255);
    return 0;
}
#else
    csr[0x460/4]=(5u<<8)|step;
    int rc=phy_receive(0);
    if (rc==5 && link_test.tx_done==step && link_test.tx_status==1) {
        /* A missing reply can be requested again, with a fresh CCMP PN. */
        transfer.timeouts++;
        return 0;
    }
    if (rc || link_test.tx_status!=1) return rc ? rc : 13;
    return 0;
}
static int round_trip(u64 start) {
    if (message.verified!=MESSAGE_BYTES || !object.pn || link_test.tx!=CHALLENGE_STEP) return 27;
    object.data=(u8 *)((u64)p-OBJECT);
    u64 then=ticks();
    while (transfer.down!=ALL_PARTS) {
        int rc=transfer_send(start,NEXT,0);
        if (rc) return rc;
    }
    if (!check_download()) return 28;
    transfer.down_us=(ticks()-then)*1000/tick;
    then=ticks();
    while (!transfer.confirmed) {
        for (u32 i=0;i<PARTS;i++) if (!(transfer.up&(1u<<i))) {
            int rc=transfer_send(start,BACK,i);
            if (rc) return rc;
#if WINDOW
            i=object.index;
#endif
        }
        int rc;
        do {
            rc=transfer_send(start,POLL,0);
            if (rc) return rc;
        } while (!object.receipt);
    }
    transfer.up_us=(ticks()-then)*1000/tick;
    return 0;
}
#endif
