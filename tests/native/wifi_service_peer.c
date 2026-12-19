/* A test-only bridge between the Python echo endpoint and the actual C
 * station after a simulated association. No socket, PCI or wall clock. */
#include "wifi_service_sim.h"

void peer_setup(const u8 *group,const u8 *ap,const u8 *station,const u8 *test_key) {
    setup();
    struct group_key *slot=(void *)p[PAIR_SLOT];
    memcpy(slot->pmk,test_key,32);
    memcpy(network,group,24);
    memcpy(owner,ap,6);
    memcpy(local,station,6);
    link_test.auth=link_test.assoc=link_test.aid=1;
    link_test.event=1;
    association.period=2;
    association.sent=1;
    assert(join_reply(0x1b0028,0,0));
    simulated_clock+=20*tick;
}
int peer_request(int action,u32 offset,u8 *data,u32 n) {
    /* Both scheduler pointer reads use this simulated indirect register. */
    csr[0x450/4]=link_test.tx_done&255;
    return positron(0,action ? ACTION : REPORT,offset,data,n);
}
int peer_send(u8 *dst) {
    if (service.phase==BEGIN) turn();
    if (link_test.tx==link_test.tx_done) return 0;
    u8 *cmd=outgoing();
    int size=word(cmd+4)-40;
    assert(size==72 || size==1100);
    memcpy(dst,cmd+100,size);
    complete();
    return size;
}
void peer_reply(const u8 *data,u32 size) {
    assert(size==72 || size==76 || size==1100);
    memcpy(packet(size),data,size);
    turn();
}
void peer_wait(u32 ms) {
    simulated_clock+=ms*tick;
    if (service.phase!=CLOSED && !association.interval_ended && ms>=1000) {
        u32 end[6]={0,0,0,0,2,1};
        assert(join_notice(0x8000002a,end,24));
    }
    assert(!positron(0,TICK,0,0,0));
}
void peer_cancel(int ack) {
    csr[RESET]=ack ? 0x100 : 0;
    assert(!positron(0,PAUSE,0,0,0));
}
