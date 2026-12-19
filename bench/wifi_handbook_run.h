/* One operation per association. The Bluetooth action names both the
 * operation and the exact public archive. A repeat can only send the
 * existing receipt. It cannot restart a download or publish another copy. */
_Static_assert(BOOK_PAGE>=RX_SPARE+RX_GROUP,"keep the receive buffers separate");

static int service_action(u32 i,const u8 *data,u32 n) {
    if (i!=32768 || n!=64 || service.phase!=IDLE) return -1;
    if (service.requested) {
        if (book.commits!=1 || !key_equal(receipt.id,data,32) ||
            !key_equal(receipt.digest,data+32,32)) return -1;
        if (book.seen || service.commands>=2) return 0;
        service.phase=RETURNING;
    } else {
        copy(receipt.id,data,32);
        copy(receipt.digest,data+32,32);
        service.requested=1;
        service.phase=BEGIN;
        batch_at=ticks();
    }
    service.commands++;
    return 0;
}

static int send_receipt(u64 now) {
    if (book.commits!=1 || book.sends>=2) return 31;
    sent_at=now;
    service.phase=RECEIPT;
    book.sends++;
    return transfer_send(now,POLL,0);
}

static int publish_handbook(void) {
    u8 digest[32];
    if (book.commits || book.windows!=WINDOWS || book.blocks!=WINDOWS*PARTS ||
        transfer.rejected) return 31;
    u64 start=ticks();
    hash256(handbook(),BOOK_BYTES,digest);
    book.hash_us=micros(ticks()-start);
    if (!key_equal(digest,receipt.digest,32)) return 28;
    copy(receipt.label,(const u8 *)"POS1SAVE",8);
    receipt.length=BOOK_BYTES;
    receipt.commits=1;
    mac256(receipt.tag,object.key,(const u8 *)&receipt,80);
    hash256((const u8 *)&receipt,sizeof(receipt),receipt_hash);
    book.commits++;
    service.completed=1;
    transfer.checked=BOOK_BYTES;
    u64 now=ticks();
    transfer.down_us=micros(now-direction_at);
    service.batch_us=micros(now-batch_at);
    return send_receipt(now);
}

static int advance(u64 now) {
    if (service.phase==IDLE) return 0;
    service.busy_turns++;
    if (service.phase==BEGIN) {
        if (now-opened<20*tick) return 0;
        if (link_test.tx!=link_test.tx_done || link_test.tx_status!=1 ||
            !wpa.fourth || !workspace.verified || !original) return 22;
        copy(challenge_data.request+8,receipt.id,32);
        const struct group_key *slot=(const void *)p[PAIR_SLOT];
        sign_message(slot->pmk);
        began=now;
        first_challenge=link_test.tx+1;
        send_challenge();
        return 0;
    }
    if (service.phase==RETURNING) return send_receipt(now);
    u64 elapsed=now-sent_at;
    if (link_test.tx!=link_test.tx_done) return elapsed>EXCHANGE_MS*tick ? 30 : 0;
    if (link_test.tx_status!=1 && !unconfirmed()) return 13;
    u32 wait_us=micros(elapsed);
    if (wait_us>service.max_wait_us) service.max_wait_us=wait_us;
    if (service.phase==RECEIPT) {
        if (!object.receipt && elapsed<750*tick) return 0;
        if (object.receipt) {
            book.seen=1;
            transfer.confirmed=BOOK_BYTES;
        } else book.missed++;
        book.receipt_us+=wait_us;
        service.phase=IDLE;
        return 0;
    }
    if (now-began>DATA_MS*tick) return 25;
    if (service.phase==CHALLENGE) {
        if (!message.verified && unconfirmed() && elapsed>=50*tick &&
            challenge_step-first_challenge<2) {
            traffic.repeated++;
            send_challenge();
            return 0;
        }
        if (message.verified!=MESSAGE_BYTES) return elapsed>300*tick ? 24 : 0;
        if (!object.pn) return 27;
        message.elapsed_us=micros(now-began);
        object.data=handbook();
        direction_at=now;
        service.phase=DOWNLOAD;
    } else if (!transfer_ready()) {
        if (elapsed<(unconfirmed() ? 50 : EXCHANGE_MS)*tick) return 0;
        transfer.timeouts++;
    }
    if (transfer.down==ALL_PARTS) {
        if (++book.windows==WINDOWS) return publish_handbook();
        transfer.down=0;
    }
    if (transfer.reads>=READ_LIMIT) return 25;
    sent_at=now;
    return transfer_send(began,NEXT,0);
}
