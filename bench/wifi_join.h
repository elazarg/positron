/* One ordinary managed client of the temporary POSITRON group.
 * No frame input. The signed body supplies two local addresses and
 * the public name of this run's group. Keys do not travel in the body. */
static volatile u8 invitation[40]="POSITRON-MANAGED-STATION-CH1";
static u8 owner[6], local[6], network[24];
static struct {
    u32 stage, error, sent, replies, last, cause, faults, elapsed_us;
    u32 queue, added, updated, event, started, ended, seen, matched;
    u32 tx, tx_done, tx_length, tx_status, auth, assoc, aid, eapol;
    u32 rd, wr, lmac, umac, power, rx, config, control;
} link_test;
static u32 event_id;
static const u8 rsn_ie[]={48,20,1,0,0,15,172,4,1,0,0,15,172,4,1,0,0,15,172,2,0,0};

static int same_bytes(const volatile u8 *a,const u8 *b,u32 n) {
    for (u32 i=0;i<n;i++) if (a[i]!=b[i]) return 0;
    return 1;
}
#if WPA
#include "wifi_wpa.h"
#if MESSAGE
#include "wifi_message.h"
#endif
#endif
static int invited(void) {
    for (u32 i=0;i<6;i++) { owner[i]=invitation[4+i]; local[i]=invitation[10+i]; }
    for (u32 i=0;i<24;i++) network[i]=invitation[16+i];
    if (invitation[0]!=1 || invitation[1]>1 || invitation[2] || invitation[3] ||
        owner[0]!=2 || local[0]!=2 || same_bytes(owner,local,6) ||
        !same_bytes(network,(const u8 *)"DIRECT-",7) ||
        !same_bytes(network+15,(const u8 *)"-POSITRON",9)) return 0;
    for (u32 i=7;i<15;i++)
        if (!((network[i]>='0' && network[i]<='9') ||
              (network[i]>='a' && network[i]<='f'))) return 0;
    link_test.control=invitation[1];
    return 1;
}

static void set_address(volatile u32 *b,const u8 *address) {
    for (u32 i=0;i<6;i++) ((volatile u8 *)b)[i]=address[i];
}
#if RESIDENT
#include "wifi_associated.h"
#endif
/* The owner shares its radio with the uplink. Version 76 allows a
 * second 1.1 s for discovery. Keep the time for replies and keys. */
enum {
    EXTRA_WAIT=LONG_DISCOVERY ? 1100 : 0,
    PROTECT_TU=RESIDENT ? 1800+EXTRA_WAIT : LINKED ? 2800 : 850,
    BEACON_WAIT_MS=RESIDENT ? 1100+EXTRA_WAIT : 300,
    JOIN_BY_MS=RESIDENT ? 1450+EXTRA_WAIT : 650,
    KEYS_BY_MS=RESIDENT ? 1650+EXTRA_WAIT : 750
};
_Static_assert(BEACON_WAIT_MS<JOIN_BY_MS && JOIN_BY_MS<KEYS_BY_MS &&
               KEYS_BY_MS*1000<PROTECT_TU*1024,"association interval");
static u32 join_command(volatile u32 *b,u32 n,u32 *size) {
    if (n==16) return aux_command(b,16,size);
    if (n==17) return station_command(b,16,size);
    if (n==18 || (RESIDENT && n==27)) {
        u32 id=station_command(b,17,size);
        set_address(b+4,local);
        set_address(b+6,owner);
        b[29]=100; /* beacon interval in TU, checked against our group */
#if RESIDENT
        if (n==27) mark_associated(b);
#endif
        return id;
    }
    if (n==20) return station_command(b,18,size);
    *size=n==19 ? 44 : n==22 ? 12 : n==24 ? 36 : 48;
    for (u32 i=0;i<*size/4;i++) b[i]=0;
    if (n==19) {
        b[2]=8*5; /* REDUCE_TX_POWER v5, MAC 0, request 5 dBm */
        return 0x9f;
    }
    if (n==21 || n==23) {
        b[0]=0xffff0000|(n==23);
        set_address(b+2,owner);
        b[6]=0x3c020000; /* one stream, no HT */
        if (n==23) { b[4]=0x8000; b[10]=1u<<5; }
        return 0x18;
    }
    if (n==22) {
        b[0]=0x05080000; /* queue 5, management TID 8, peer slot 0 */
        b[1]=0x40030001; /* 64 entries, voice FIFO, no aggregation */
        return 0x1d;
    }
    b[1]=1;
    b[4]=200;
    b[6]=1;
    b[7]=PROTECT_TU;
    b[8]=0x08030001; /* one immediate association interval with start/end */
    return 0x29;
}

static int join_reply(u32 h,const volatile u32 *d,u32 bytes) {
    switch (h) {
#if RESIDENT
    case 0x1b0028:
        if (!association.sent || association.acknowledged) return 0;
        association.acknowledged=1;
        return 1;
#endif
#if WPA
    case 0x190017: case 0x1a0017:
        wpa.reply_bytes=bytes;
        if (bytes!=4) return 0;
        if (h==0x190017) wpa.pair_status=d[0];
        else wpa.group_status=d[0];
        return d[0]==1;
#endif
    case 0x100500: return bytes==0;
    case 0x110008: case 0x120028: return 1;
    case 0x13009f: link_test.power=1; return 1;
    case 0x14002b: return bytes==4 && !d[0];
    case 0x150018: return bytes==4 && (link_test.added=d[0])==1;
    case 0x16001d: return bytes==4 && (link_test.queue=d[0])==0x05080000;
    case 0x170018: return bytes==4 && (link_test.updated=d[0])==1;
    case 0x180029:
        /* Wait for a matching start notification to confirm scheduling. */
        if (bytes!=16 || d[1] || d[3] || d[0]>1) {
            link_test.event=bytes<<24;
            if (bytes==16) link_test.event|=(d[0]&255)|((d[1]&255)<<8)|((d[3]&255)<<16);
            return 0;
        }
        event_id=d[2];
        link_test.event=d[0]+1;
        return 1;
    }
    return 0;
}

/* Check this group's own beacon. Only CCMP, one PSK suite, no
 * required management protection, and a fixed 20 MHz channel. */
#if RESIDENT
static int group_beacon(const volatile u8 *m,u32 length,u32 arrival) {
    u32 tim=0;
#else
static int group_beacon(const volatile u8 *m,u32 length) {
#endif
    if (length<36 || !(m[34]&1) || !(m[34]&16) || m[32]!=100 || m[33]) return 0;
    for (u32 i=4;i<10;i++) if (m[i]!=255) return 0;
    u32 flags=0;
#if WPA
    u32 rsn=0, extension=0;
#endif
    for (u32 i=36;i<length;) {
        if (length-i<2) return 0;
        u32 id=m[i],size=m[i+1];
        i+=2;
        if (size>length-i) return 0;
        if (id==0) {
            if ((flags&1) || size!=24 || !same_bytes(m+i,network,24)) return 0;
            flags|=1;
        } else if (id==3) {
            if ((flags&2) || size!=1 || m[i]!=1) return 0;
            flags|=2;
#if RESIDENT
        } else if (id==5) {
            if (tim || size<4 || !m[i+1] || m[i]>=m[i+1]) return 0;
            tim=i;
#endif
        } else if (id==48) {
            if ((flags&4) || (size!=18 && size!=20) ||
                !same_bytes(m+i,rsn_ie+2,18) || (size==20 && (m[i+18]&64))) return 0;
            flags|=4;
#if WPA
            rsn=i-2;
        } else if (id==244) {
            /* RSNXE length is also encoded as N-1 in the first nibble. */
            if (extension || !size || size>16 || (m[i]&15u)!=size-1) return 0;
            extension=i-2;
#endif
        } else if (id==37 || id==60) return 0; /* channel switch */
        i+=size;
    }
    if (flags!=7) return 0;
#if RESIDENT
    if (!tim) return 0;
    if (!association.sent) beacon_time(m,tim,arrival);
#endif
#if WPA
    /* Commit only a complete match. A rejected beacon must not leave
     * an extension behind for a later attempt without one. */
    if (!link_test.matched) {
        handshake.ap_len=m[rsn+1]+2;
        for (u32 j=0;j<handshake.ap_len;j++) handshake.ap_rsn[j]=m[rsn+j];
        handshake.ext_len=extension ? m[extension+1]+2 : 0;
        for (u32 j=0;j<handshake.ext_len;j++) handshake.ext[j]=m[extension+j];
    }
#endif
    return 1;
}

static void station_receive(const volatile u32 *d,u32 bytes) {
    if (bytes<72 || (d[0]>>24&32) || (d[3]&3)!=3 || ((d[8]>>16)&255)!=1) return;
    u32 len=d[0]&65535;
    if (len<24 || len>bytes-48) return;
    const volatile u8 *m=(const volatile u8 *)(d+12);
    link_test.rx=1;
    if (!same_bytes(m+10,owner,6)) return;
    if (m[0]==0x80 && !(m[1]&0x47) && same_bytes(m+16,owner,6)) {
        link_test.seen=1;
#if RESIDENT
        if (group_beacon(m,len,d[9])) {
            link_test.matched=1;
            traffic.beacons++;
        }
#else
        if (group_beacon(m,len)) link_test.matched=1;
#endif
        return;
    }
    if (!same_bytes(m+4,local,6) || len<30) return;
#if MESSAGE
    if (m[1]&0x40) {
#if TRANSFER
        if (link_test.tx>CHALLENGE_STEP) receive_transfer(m,len,d[3],d[0]);
        else
#endif
        receive_message(m,len,d[3],d[0]);
        return;
    }
#endif
    if (m[1]&0x44) return;
    if (m[1]&3) {
#if WPA
        receive_key(m,len);
#else
        /* An initial EAPOL indication is separate from a secure port. */
        static const u8 eap[]={170,170,3,0,0,0,0x88,0x8e};
        u32 hdr=m[0]==0x88 ? 26 : 24;
        if (link_test.assoc==1 && (m[0]==8 || m[0]==0x88) && (m[1]&3)==2 &&
            len>=hdr+12 && same_bytes(m+hdr,eap,8)) link_test.eapol=1;
#endif
        return;
    }
    if (!same_bytes(m+16,owner,6)) return;
    u32 status=1+m[28]+256*m[29];
    if (link_test.tx==1 && m[0]==0xb0 && !m[24] && !m[25] && m[26]==2 && !m[27])
        link_test.auth=status;
    if (link_test.tx==2 && m[0]==0x10) {
        link_test.assoc=1+m[26]+256*m[27];
        link_test.aid=m[28]+256*(m[29]&63);
    }
}

static int join_notice(u32 h,const volatile u32 *d,u32 bytes) {
    if ((h&0xfeff)==0xc1) station_receive(d,bytes);
    if ((h&0xfeff)==0x2a) {
        if (bytes!=24 || d[3] || d[2]!=event_id || !link_test.event) return 0;
#if RESIDENT
        if (d[4]&2 && association.acknowledged) {
            association.interval_ended=1;
            association.tx_at_end=link_test.tx;
        } else
#endif
        if (d[4]&2) link_test.ended=1;
        if ((d[4]&1) && d[5]) link_test.started=1;
    }
    if ((h&0xfeff)==0x1c) {
        link_test.tx_length=bytes;
        if (!link_test.tx || link_test.tx_done==link_test.tx || bytes!=44 ||
            (d[0]&255)!=1 || ((h>>16)&0x7fff)!=0x500+(RESIDENT ? (link_test.tx_done&255) : WINDOW ? link_test.tx_done : link_test.tx-1)) return 0;
        link_test.tx_status=d[9]&255;
        link_test.tx_done++;
#if RESIDENT
        traffic.completions++;
        traffic.successes+=link_test.tx_status==1;
        traffic.retries+=d[0]>>24;
        traffic.queue_index=(h>>16)&255;
        traffic.status=d[9]&65535;
        traffic.ssn=d[10]&4095;
        if (unconfirmed()) {
            traffic.unconfirmed++;
            return 1;
        }
#endif
#if WINDOW
        /* Check each completion even when several were submitted together. */
        if (link_test.tx_status!=1) return 0;
#endif
    }
    return 1;
}

/* Two fixed management requests. The protected data port remains closed. */
static u32 management_body(u8 *b,u32 step) {
    static const u8 rates[]={1,8,0x8c,18,0x98,36,0xb0,72,96,108};
    if (step==1) {
        put(b,0); put(b+2,1); put(b+4,0);
        return 6;
    }
    put(b,0x0431); put(b+2,1);
    b[4]=0; b[5]=24;
    copy(b+6,network,24);
    copy(b+30,rates,sizeof(rates));
    copy(b+40,rsn_ie,sizeof(rsn_ie));
    return 40+sizeof(rsn_ie);
}

/* The first twenty bytes include the write-back scratch field. Keep
 * them separate from the header and body as in iwlwifi pcie/tx.c. */
static void join_descriptor(u32 step) {
    u32 index=RESIDENT ? ((step-1)&255) : step-1;
    u64 addr=bus(CMD)+1024+256*index;
    u32 *c=(void *)((u8 *)p[EXTRA+CMD]+1024+(LINKED && step>5 ? 0 : index*256));
#if TRANSFER
    if (step>5) {
        addr=(u64)p[7];
#if WINDOW
        /* Three 1,280-byte slots hold complete commands with separate scratch. */
        if (object.kind==BACK) addr+=1280*(object.index%3);
#endif
        c=(void *)addr;
    }
#endif
    u8 *m=(u8 *)(c+15);
#if RESIDENT
    u8 *d=(u8 *)p[tx_page(index)]+128*(index%32);
#elif LINKED
    u8 *d=(u8 *)p[EXTRA+TFD+1+index/32]+128*(index%32);
#else
    u8 *d=(u8 *)p[EXTRA+TFD+1]+128*index;
#endif
    for (u32 i=0;i<64;i++) c[i]=0;
    for (u32 i=0;i<128;i++) d[i]=0;
    m[0]=step==1 ? 0xb0 : 0;
    copy(m+4,owner,6); copy(m+10,local,6); copy(m+16,owner,6);
    u32 body;
#if WPA
    if (step>2) {
        m[0]=8; m[1]=1; /* ordinary unicast data to the distribution system */
#if MESSAGE
        if (step>=5) body=message_body(c,m,step);
        else
#endif
        body=key_body(m+24,step);
    } else
#endif
    body=management_body(m+24,step);
    c[0]=0x0500001c|(index<<16);
    c[1]=(12u<<24)|(24+body); /* header size in 16-bit words */
#if MESSAGE
    if (step>=5) c[1]+=4u<<24; /* include CCMP IV in header size */
#endif
    c[2]=(1u<<13)|(3u<<11)|8; /* sequence, management priority, ACK */
    c[4]=0x800d; /* unshared antenna B, legacy OFDM 6 Mbps */
#if TX24
    /* Only the sixteen return blocks use the higher of two advertised rates. */
    if (step>5 && object.kind==BACK) c[4]=0x8009; /* OFDM 24 Mbps */
#endif
    c[11]=0xffffffff;
    c[12]=addr+12;
    c[13]=(addr>>32)|(60<<8)|(15<<16)|(8u<<24);
    c[14]=step==1 ? 2 : 3;
#if WPA
    if (step>2) { c[13]&=0xffffff; c[14]=2; } /* non-QoS, port control */
#endif
    d[3]=3;
    u32 offset=0;
    for (u32 i=0;i<3;i++) {
        u32 len=i==0 ? 20 : i==1 ? 64 : body;
        u8 *tb=d+4+6*i;
        u64 a=addr+offset;
        put(tb,a); put(tb+2,a>>16); put(tb+4,(len<<4)|(a>>32));
        offset+=len;
    }
    /* 320 halfwords per queue. The first 64 counts have a second copy. */
    u8 *bc=(u8 *)p[EXTRA+CMD]+5*640;
    u32 words=(24+body+8+3)/4; /* frame plus CRC and delimiter */
#if MESSAGE
    if (step>=5) words+=2; /* eight-byte MIC */
#endif
    put(bc+2*index,words);
    if (!LINKED || index<64) put(bc+512+2*index,words);
    sync(bc,640);
#if TRANSFER
    sync(c,step>5 ? 84+body : 256);
#else
    sync(c,256);
#endif
    sync(d,128);
}
/* Keep only scheduler and error codes, never receive data. */
static struct {
    u32 queues, chained, active, fifo, channel, dma, dma_error;
    u32 before, scratch, last_cmd, handler, at_us, idle_us, consumed, closed, posted;
} scheduling;
