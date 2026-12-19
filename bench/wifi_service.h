/* A station owns both queues until an explicit stop or loss of its lease.
 * Each TICK drains at most eight buffers and submits at most one batch.
 * No data-path operation waits for the radio, Bluetooth or a peer. */
enum { IDLE=1, BEGIN, CHALLENGE, DOWNLOAD, RETURNING, RECEIPT, CLOSED };
enum { BATCH_MAX=64, SESSION_MAX=4096, EXCHANGE_MS=250 };
_Static_assert(SESSION_MAX*28+4<0x1000000,"packet number range");
_Static_assert(TX_TAIL==PAIR_SLOT+1 && TX_TAIL+48<440,"private page after pairing");
static struct {
    u32 phase, error, commands, requested, completed, turns, max_turn_us, max_gap_us;
    u32 reads, writes, polls, timeouts, rejected, duplicates, active_ms, batch_us;
    u32 tx, done, consumed, submitted, busy_turns, max_wait_us, final_phase, cleared;
} service;
static u64 opened, last_turn, began, sent_at, direction_at, batch_at;
#if !HANDBOOK
static struct sample { u32 message_us, down_us, up_us; } samples[BATCH_MAX];
static u32 first_object;
#endif

static u32 micros(u64 dt) { return dt*1000/tick; }
static void service_open(void) {
    opened=last_turn=ticks();
    service.phase=IDLE;
    link_test.stage=11;
}
#if !HANDBOOK
static int service_action(u32 i,const u8 *data,u32 n) {
    /* A sequence-checked operator action sets a target. Re-reading the
     * progress page never admits another batch. */
    if (i!=32768 || n!=2 || service.phase!=IDLE) return -1;
    u32 count=word(data);
    if (!count || count>BATCH_MAX || service.completed>SESSION_MAX-count) return -1;
    first_object=service.completed;
    service.requested=first_object+count;
    service.commands++;
    service.batch_us=0;
    batch_at=ticks();
    service.phase=BEGIN;
    return 0;
}
#endif
static int service_report(u32 page,u8 *dst,u32 n) {
    if (page==52 && n>=sizeof(traffic)) {
        copy(dst,(const u8 *)&traffic,sizeof(traffic));
        return sizeof(traffic);
    }
    if (page==51 && n>=sizeof(workspace)) {
        copy(dst,(const u8 *)&workspace,sizeof(workspace));
        return sizeof(workspace);
    }
    if (page==50 && n>=sizeof(association)) {
        copy(dst,(const u8 *)&association,sizeof(association));
        return sizeof(association);
    }
    if (page==41 && n>=sizeof(service)) {
        copy(dst,(const u8 *)&service,sizeof(service));
        return sizeof(service);
    }
#if HANDBOOK
    if (page==54 && n>=sizeof(book)) {
        copy(dst,(const u8 *)&book,sizeof(book));
        return sizeof(book);
    }
    if (service.phase!=IDLE || book.commits!=1) return -1;
    if (page==53 && n>=sizeof(receipt)) {
        copy(dst,(const u8 *)&receipt,sizeof(receipt));
        return sizeof(receipt);
    }
    if (page<64 || page>=64+BOOK_BYTES/128 || n<128) return -1;
    copy(dst,handbook()+(page-64)*128,128);
    return 128;
#else
    /* Return only complete timings for the requested batch. */
    if (page<42 || page>49 || n<8*sizeof(*samples)) return -1;
    u32 at=(page-42)*8;
    if (at>=service.completed-first_object) return -1;
    u32 count=service.completed-first_object-at;
    u32 bytes=(count>8 ? 8 : count)*sizeof(*samples);
    copy(dst,(const u8 *)(samples+at),bytes);
    return bytes;
#endif
}

static void account_object(void) {
    service.reads+=transfer.reads;
    service.writes+=transfer.writes;
    service.polls+=transfer.polls;
    service.timeouts+=transfer.timeouts;
    service.rejected+=transfer.rejected;
    service.duplicates+=transfer.duplicates;
}
static void send_challenge(void) {
    challenge_step=link_test.tx+1;
    join_descriptor(challenge_step);
    link_test.tx=challenge_step;
    link_test.tx_status=0;
    message.sent=MESSAGE_BYTES;
    sent_at=ticks();
    service.phase=CHALLENGE;
    csr[0x460/4]=(5u<<8)|(challenge_step&255);
}
#if HANDBOOK
#include "wifi_handbook_run.h"
#else
static int begin_object(u64 now) {
    if (link_test.tx!=link_test.tx_done || (link_test.tx_status!=1 && !unconfirmed()) ||
        !wpa.fourth || !random32(challenge_data.request+8)) return 22;
    erase(&message,sizeof(message));
    erase(&transfer,sizeof(transfer));
    const struct group_key *slot=(const void *)p[PAIR_SLOT];
    sign_message(slot->pmk);
    began=now;
    first_challenge=link_test.tx+1;
    send_challenge();
    return 0;
}
static int advance(u64 now) {
    if (service.phase==IDLE) return 0;
    service.busy_turns++;
    if (service.phase==BEGIN) {
        if (now-opened<20*tick) return 0;
        return begin_object(now);
    }
    u64 elapsed=now-sent_at;
    if (link_test.tx_done!=link_test.tx) return elapsed>EXCHANGE_MS*tick ? 30 : 0;
    if (link_test.tx_status!=1 && !unconfirmed()) return 13;
    if (now-began>DATA_MS*tick) return 25;
    u32 wait_us=micros(elapsed);
    if (wait_us>service.max_wait_us) service.max_wait_us=wait_us;
    u32 index=0;
    if (service.phase==CHALLENGE) {
        /* Retry the same unanswered request only on an explicit zero
         * completion. Keep its identity and deadline, advance the PN. */
        if (!message.verified && unconfirmed() && elapsed>=50*tick &&
            challenge_step-first_challenge<2) {
            traffic.repeated++;
            send_challenge();
            return 0;
        }
        if (message.verified!=MESSAGE_BYTES) return elapsed>300*tick ? 24 : 0;
        if (!object.pn) return 27;
        message.elapsed_us=micros(now-began);
        object.data=(u8 *)((u64)p-OBJECT);
        direction_at=now;
        service.phase=DOWNLOAD;
    } else if (!transfer_ready()) {
        if (elapsed<(unconfirmed() ? 50 : EXCHANGE_MS)*tick) return 0;
        transfer.timeouts++;
        /* A completed poll or read may be repeated with a fresh PN. */
        if (service.phase==RECEIPT) {
            sent_at=now;
            return transfer_send(began,POLL,0);
        }
    }
    if (service.phase==DOWNLOAD) {
        if (transfer.down!=ALL_PARTS) {
            sent_at=now;
            return transfer_send(began,NEXT,0);
        }
        if (!check_download()) return 28;
        u64 checked=ticks();
        transfer.down_us=micros(checked-direction_at);
        direction_at=checked;
    } else if (service.phase==RETURNING) index=object.index+1;
    else if (service.phase==RECEIPT && transfer.confirmed) {
        if (transfer.confirmed!=OBJECT || transfer.checked!=OBJECT ||
            transfer.up!=ALL_PARTS || transfer.rejected) return 31;
        transfer.up_us=micros(now-direction_at);
        samples[service.completed-first_object]=(struct sample){
            message.elapsed_us,transfer.down_us,transfer.up_us};
        service.completed++;
        account_object();
        u64 pn=object.pn;
        clear_transfer();
        object.pn=pn;
        erase(&challenge_data,sizeof(challenge_data));
        if (service.completed==service.requested) {
            service.phase=IDLE;
            service.batch_us=micros(ticks()-batch_at);
        } else service.phase=BEGIN;
        return 0;
    }
    /* A receipt reports the missing blocks. Only advance past a submitted
     * window after all of its hardware completions have arrived. */
    while (index<PARTS && (transfer.up&(1u<<index))) index++;
    sent_at=ticks();
    service.phase=index<PARTS ? RETURNING : RECEIPT;
    return transfer_send(began,index<PARTS ? BACK : POLL,index);
}
#endif

static void snapshot_service(void) {
    service.tx=link_test.tx;
    service.done=link_test.tx_done;
    service.consumed=phy.consumed;
    service.submitted=csr[0x1c80/4];
    service.active_ms=(ticks()-opened)/tick;
}
static int service_tick(void) {
    u64 now=ticks();
    const struct group_key *slot=(const void *)p[PAIR_SLOT];
    u32 gap=micros(now-last_turn);
    if (gap>service.max_gap_us) service.max_gap_us=gap;
    last_turn=now;
    service.turns++;
    if (!slot->since || now-slot->since>=3600000ull*tick) return 32;
    int rc=phy_receive(POLL_ONLY);
    if (!rc) rc=advance(ticks());
    snapshot_service();
    u32 us=micros(ticks()-now);
    if (us>service.max_turn_us) service.max_turn_us=us;
    return rc;
}
static void service_close(u32 error) {
    if (service.phase==CLOSED) return;
    if (HANDBOOK || service.phase>=CHALLENGE) account_object();
    if (service.phase) {
        snapshot_service();
        link_test.elapsed_us=micros(ticks()-opened);
        link_test.last=phy.last;
        link_test.faults=vtd[0x34/4];
        link_test.cause=csr[INTA];
        if (phy_ready()) {
            link_test.rd=prph(0xa02c7c)&255;
            link_test.wr=prph(0xa02c2c)&255;
            scheduling.consumed=phy.consumed;
            scheduling.closed=p[10][256]&511;
            scheduling.posted=service.submitted;
            scheduling.dma_error=csr[0x1eb8/4];
            if (link_test.cause&(1u<<25)) {
                csr[0x40c/4]=0x813a34;
                link_test.lmac=csr[0x41c/4];
                csr[0x40c/4]=0x8800c8;
                link_test.umac=csr[0x41c/4];
            }
        }
    }
    service.final_phase=service.phase;
    service.phase=CLOSED;
    service.error=link_test.error=error;
    clear_transfer();
    erase(&challenge_data,sizeof(challenge_data));
    erase(&handshake,sizeof(handshake));
}
