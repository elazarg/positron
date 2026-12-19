#if RESIDENT
/* Verify the complete descriptor before making it visible to firmware. */
static int associate_mac(void) {
    if (!association.period || !phy_ready() || link_test.ended) return 34;
    if (phy_descriptor(27)!=0x1b0028 || p[7][0]!=(148ull<<32|0x1b0128)) return 35;
    association.sent=1;
    csr[0x460/4]=28;
    int rc=phy_receive(0x1b0028);
    if (rc) return rc;
    return association.acknowledged && !link_test.ended ? 0 : 35;
}
#endif
static void try_group(void) {
    link_test.stage=1;
    if (profile.stage!=3 || profile.faults || profile.error ||
        profile.country!=0x3030 || profile.source!=7 || profile.count!=51 ||
        !(profile.valid_24&1) || profile.channel_1!=0x34b ||
        !invited() || !phy_ready() || !aux_space()) return;
#if WPA
    if (link_test.control || !paired()) { link_test.error=17; return; }
    wpa.ready=1;
#endif
    /* Paging has completed. Keep both active byte-count tables in
     * CMD and the two transmit buffers between them. */
    for (u32 i=0;i<512;i++) p[EXTRA+CMD][i]=0;
    sync(p[EXTRA+CMD],4096);
    poke(0xa02c08,bus(CMD)>>10);
    u64 start=ticks();
    link_test.stage=2;
    for (u32 n=16;n<=24;n++) {
        if (!phy_ready()) { link_test.error=1; break; }
        if (n==22) {
            if (prph(0xa02d20)&8) { link_test.error=10; break; }
            csr[0x19e4/4]=bus(TFD+1)>>8;
            /* Management queue uses FIFO 3. Command queue uses FIFO 7. */
            poke(0xa02c10,255);
            for (u32 f=0;f<7;f++) csr[(0x1d00+32*f)/4]=0x80000008;
            csr[0x460/4]=5u<<8;
        }
        u32 reply=phy_descriptor(n);
        link_test.sent++;
        csr[0x460/4]=n+1;
        link_test.error=phy_receive(reply);
        if (link_test.error) break;
        link_test.replies++;
    }
    if (!link_test.error) {
        link_test.config=prph(0xa02d20);
        scheduling.queues=prph(0xa02e54);
        scheduling.chained=prph(0xa02ce8);
        scheduling.active=prph(0xa02c14);
        scheduling.fifo=prph(0xa02c10);
        scheduling.channel=csr[0x1d60/4];
        link_test.stage=3;
        if ((link_test.config&15)!=11 || (prph(0xa02c7c)&255) ||
            (prph(0xa02c2c)&255)) link_test.error=11;
        else link_test.error=phy_receive(0);
    }
    for (u32 step=1;step<=2 && !link_test.error && !link_test.control;step++) {
        if (!phy_ready() || !link_test.started || !link_test.matched ||
            link_test.ended || !link_test.power || (step==2 && link_test.auth!=1) ||
            ticks()-start>JOIN_BY_MS*tick) { link_test.error=12; break; }
        link_test.stage=3+step;
        scheduling.before=(ticks()-start)*1000/tick;
        join_descriptor(step);
        link_test.tx=step;
        link_test.tx_status=0;
        csr[0x460/4]=(5u<<8)|step;
        link_test.error=phy_receive(0);
        if (!link_test.error && link_test.tx_status!=1) link_test.error=13;
    }
#if WPA
    if (!link_test.error && link_test.assoc==1 && link_test.aid && link_test.aid<=2007) {
        link_test.stage=6;
        link_test.error=finish_keys(start);
        if (!link_test.error) link_test.stage=7;
#if MESSAGE
        if (!link_test.error) {
#if RESIDENT
            link_test.error=associate_mac();
            if (!link_test.error) service_open();
#elif LINKED
            link_test.error=linked_transfers(start);
#else
            link_test.error=exchange_message(start);
            if (!link_test.error) link_test.stage=8;
#if TRANSFER
            if (!link_test.error) {
                transfer.error=round_trip(start);
                link_test.error=transfer.error;
                if (!link_test.error) link_test.stage=9;
            }
#endif
#endif
        }
#endif
    }
#endif
    link_test.elapsed_us=(ticks()-start)*1000/tick;
    link_test.last=phy.last;
    link_test.faults=vtd[0x34/4];
    link_test.cause=csr[INTA];
    if (phy_ready()) {
        link_test.rd=prph(0xa02c7c)&255;
        link_test.wr=prph(0xa02c2c)&255;
        scheduling.consumed=phy.consumed;
        scheduling.closed=p[10][256]&0xfff;
        scheduling.posted=csr[0x1c80/4];
        scheduling.dma=csr[0x1eb0/4];
        scheduling.dma_error=csr[0x1eb8/4];
        scheduling.scratch=(u32)(p[EXTRA+CMD][129]>>32);
        if (link_test.cause&(1u<<25)) {
            csr[0x40c/4]=0x813a30+29*4;
            scheduling.last_cmd=csr[0x41c/4];
            csr[0x40c/4]=0x813a30+37*4;
            scheduling.handler=csr[0x41c/4];
            csr[0x40c/4]=0x813a34;
            link_test.lmac=csr[0x41c/4];
            csr[0x40c/4]=0x8800c8;
            link_test.umac=csr[0x41c/4];
        }
    }
}
