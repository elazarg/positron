/* Replay both queues in memory. No PCI access, keys, Bluetooth, or radio.
 * The scripted device delivers one event per scheduler turn, with a short
 * receipt on one object and one missing read response. */
#include "wifi_service_sim.h"

static u8 src[OBJECT], digest[32];
static void object_round_trip(u32 i) {
    memset(src,i,OBJECT);
    sha256(src,OBJECT,digest);
    assert(service.phase==BEGIN);
    turn();
    assert(service.phase==CHALLENGE);
    if (i==3) {
        u8 request[72];
        memcpy(request,outgoing()+100,72);
        u32 tx=link_test.tx;
        finish_transmit(0);
        assert(link_test.tx==tx && traffic.unconfirmed==1);
        simulated_clock+=51*tick;
        turn();
        assert(link_test.tx==tx+1 && traffic.repeated==1);
        assert(!memcmp(request,outgoing()+100,72));
    }
    complete();
    memcpy(packet(72),challenge_data.reply,72);
    turn();
    assert(service.phase==DOWNLOAD);
    if (i==1) {
        complete();
        assert(!transfer.down);
        simulated_clock+=251*tick;
        turn();
        assert(transfer.timeouts==1 && transfer.reads==2);
    }
    for (u32 part=0;part<16;part++) {
        if (!(part%4)) complete();
        u8 *b=packet(1100);
        memcpy(b,"POS1DATA",8);
        put(b+8,part);
        memcpy(b+12,digest,32);
        memcpy(b+76,src+PART*part,PART);
        block_tag(b+44,b,b+76);
        turn();
    }
    assert(service.phase==RETURNING);
    for (int part=0;part<16;part++) {
        assert(!memcmp(outgoing()+176,src+part*PART,PART));
        if (i==4 && part==2) finish_transmit(0);
        else complete();
    }
    assert(service.phase==RECEIPT);
    if (i==5) {
        finish_transmit(0);
        simulated_clock+=51*tick;
        turn();
        assert(transfer.polls==2 && !transfer.confirmed);
    }
    complete();
    if (i==2) {
        u8 *b=packet(76);
        memcpy(b,"POS1DONE",8);
        put(b+8,0xfffd);
        mac256(b+44,object.key,b,44);
        turn();
        assert(service.phase==RETURNING && object.index==1);
        complete();
        assert(service.phase==RECEIPT);
        complete();
    }
    u8 *b=packet(76);
    memcpy(b,"POS1DONE",8);
    put(b+8,65535);
    memcpy(b+12,digest,32);
    mac256(b+44,object.key,b,44);
    turn();
    assert(service.completed==i && object.pn==rx_pn && !object.data);
    for (u32 k=0;k<OBJECT;k++) assert(!((u8 *)pages)[k]);
}
static void association_check(void) {
    u8 beacon[100]={0};
    memset(beacon+4,255,6);
    memset(beacon+24,255,4);
    beacon[32]=100; beacon[34]=17;
    beacon[37]=24;
    copy(beacon+38,network,24);
    beacon[62]=3; beacon[63]=1; beacon[64]=1;
    copy(beacon+65,rsn_ie,sizeof(rsn_ie));
    assert(!group_beacon(beacon,87,0));
    const u8 tim[]={5,4,2,3,0,0};
    copy(beacon+87,tim,sizeof(tim));
    assert(!group_beacon(beacon,92,0));
    beacon[89]=3;
    assert(!group_beacon(beacon,93,0));
    beacon[89]=2;
    assert(group_beacon(beacon,93,123));
    link_test.aid=5;
    u32 b[37], size;
    assert(join_command(b,24,&size)==0x29 && size==36 && b[7]==1800);
    assert(BEACON_WAIT_MS*1000>=10*100*1024);
    assert(join_command(b,27,&size)==0x28 && size==148);
    assert(b[1]==2 && b[25]==1 && b[26]==204923 && b[27]==204799 && b[28]==1);
    assert(b[29]==100 && b[31]==300 && b[34]==5 && b[35]==123);
    assert(!join_reply(0x1b0028,0,0));
    /* Go through the dispatcher, descriptor and completion path. Testing
     * join_command alone missed a fall-through to the calibration array. */
    static u8 record[3084];
    static const u8 expected[28]={
        0,0x98,0x6c,0x6c,0x6c,0x6c,0x6c,0x6c,0x6c,0x6c,0x6c,0x6c,0x6c,0x6a,
        0x9b,0xc8,0,8,0x28,0x9f,0x2b,0x18,0x1d,0x18,0x29,0x17,0x17,0x28};
    assert(!phy_descriptor(0) && !phy_descriptor(2) && !phy_descriptor(28));
    assert(!phy_descriptor(32) && !phy_descriptor(0xffffffff));
    for (u32 i=0;i<RECORDS;i++) item[i]=record;
    put(record+2,3081);
    assert(!phy_descriptor(2));
    put(record+2,3080);
    u64 guard=p[8][0];
    for (u32 n=1;n<=27;n++) {
        u32 want=n<<16|(n==16 ? 0x500 : expected[n]);
        assert(phy_descriptor(n)==want);
        volatile u32 *c=(void *)p[7], *d=(void *)p[EXTRA+TFD];
        assert(c[0]==(want|0x100) && c[1]<=3084 && d[32*n]==1u<<24);
        assert(d[32*n+1]==(u32)(u64)c && p[8][0]==guard);
    }
    assert(phy.bytes==RECORDS*3084 && p[7][0]==(148ull<<32|0x1b0128));
    assert(!memcmp((void *)(p[7]+1),b,sizeof(b)));
    event(0x1b0128,0);
    assert(!associate_mac() && csr[0x460/4]==28 && p[8][0]==guard);
    assert(association.acknowledged && !join_reply(0x1b0028,0,0));
    u32 end_notice[6]={0,0,0,0,2,1};
    link_test.event=1;
    assert(join_notice(0x8000002a,end_notice,24));
    assert(association.interval_ended && !link_test.ended);
}

static void completion_check(void) {
    /* Match the queue position and the firmware's next sequence together.
     * Setup commands, bad indices and real failure codes cannot use
     * the application receipt path. */
    u32 response[11]={1};
    response[10]=5;
    link_test.tx=5;
    assert(!join_notice(0x0503001c,response,44));
    assert(link_test.tx_done==4);
    association.acknowledged=0;
    assert(!join_notice(0x0504001c,response,44));
    association.acknowledged=1;
    link_test.tx=6;
    assert(!join_notice(0x0505001c,response,44));
    link_test.tx=7;
    response[9]=0x83;
    response[10]=7;
    assert(!join_notice(0x0506001c,response,44));
    assert(traffic.unconfirmed==0);
    link_test.tx=link_test.tx_done=traffic.completions=4;
    link_test.tx_status=1;
}

int main(void) {
    setup();
    association_check();
    completion_check();
    u8 cmd[2]={0}, out[128];
    assert(service_action(32768,cmd,2)<0);
    cmd[0]=65;
    assert(service_action(32768,cmd,2)<0);
    cmd[0]=64;
    assert(!service_action(32768,cmd,2));
    assert(service_action(32768,cmd,2)<0 && service_report(42,out,128)<0);
    simulated_clock+=20*tick;
    for (u32 i=1;i<=64;i++) object_round_trip(i);
    assert(service.phase==IDLE && service.timeouts==2 && service.polls==66);
    assert(service.tx==4+64*22+5 && service.done==service.tx);
    assert(phy.consumed==slot_count && phy.consumed>4*512);
    for (u32 i=42;i<=49;i++) assert(service_report(i,out,128)==96);
    assert(service_report(53,out,128)<0 && service_report(52,out,128)==36);
    assert(service_report(51,out,128)==16 && service_report(50,out,128)==20 && service_report(41,out,95)<0);
    assert(traffic.unconfirmed==3 && traffic.completions==service.tx);
    assert(traffic.successes+traffic.unconfirmed==traffic.completions);
    assert(service_report(41,out,128)==96);
    simulated_clock+=21000*tick;
    turn();
    assert(service.phase==IDLE && service.active_ms>=21000);
    cmd[0]=1;
    assert(!service_action(32768,cmd,2));
    assert(service_report(42,out,128)<0);
    object_round_trip(65);
    assert(service_report(42,out,128)==12);
    assert(service.commands==2 && !service_action(32768,cmd,2));
    turn();
    u32 tx=link_test.tx;
    assert(tx>link_test.tx_done);
    simulated_clock+=251*tick;
    assert(!positron(0,TICK,0,0,0) && tx==link_test.tx);
    assert(report.stage==5 && service.cleared && ((struct owner *)p[TABLES])->state==STOPPED);
    assert(!positron(0,PAUSE,0,0,0));
    assert(service.error==30 && service.phase==CLOSED && service_action(32768,cmd,2)<0);
    for (u32 i=0;i<512;i++) assert(!p[PAD][i]);
    return 0;
}
