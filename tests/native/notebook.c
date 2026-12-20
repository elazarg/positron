/* Exercise the owner without firmware. Stdin carries only small test graphs. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../../gate/x86/ble/seed.h"
#include "../../bench/operator/revision.h"

static void owner(u32 worker) {
    struct request r={.worker=worker};
    struct proposal slot={42,17,0};
    u8 message[16+LIMIT_BYTES], text[LIMIT_BYTES];
    memset(text,'a',sizeof(text));
    keep(&r,text,sizeof(text));
    assert(!r.size && r.phase==IDLE);
    assert(evidence(&r,18,(u8 *)&slot,11)<0);
    assert(!evidence(&r,18,(u8 *)&slot,12));
    keep(&r,text,0);
    keep(&r,text,LIMIT_BYTES+1);
    assert(!r.size && r.phase==IDLE);
    r.offered=r.attached=0;
    keep(&r,text,sizeof(text));
    assert(r.size==LIMIT_BYTES && r.phase==WAITING && r.step==WAIT);
    text[2]='b';
    keep(&r,text,3);
    assert(r.size==LIMIT_BYTES && r.frozen[2]=='a');
    slot.folder=51;
    assert(evidence(&r,18,(u8 *)&slot,12)<0);
    slot.folder=42;
    slot.revision=0;
    assert(!evidence(&r,18,(u8 *)&slot,12) && r.step==WAIT);
    slot.revision=17;
    assert(!evidence(&r,18,(u8 *)&slot,12) && r.step==APPEND);
    memcpy(message,&r.ticket,16);
    r.worker^=1;
    decide(&r);
    assert(evidence(&r,19,message,16)<0);
    memcpy(message,&r.ticket,16);
    assert(evidence(&r,19,message,17)<0);
    assert(!evidence(&r,19,message,16));
    assert(evidence(&r,19,message,16)<0 && r.step==CHECK);
    keep(&r,text,3);
    assert(r.phase==SENT && r.size==LIMIT_BYTES);
    memcpy(message,&r.ticket,16);
    slot.revision=0; /* A full store is still readable. */
    assert(!evidence(&r,18,(u8 *)&slot,12) && r.step==CHECK);
    assert(r.ticket.revision==17);
    assert(evidence(&r,20,message,sizeof(message))<0);
    memcpy(message,&r.ticket,16);
    memcpy(message+16,r.frozen,LIMIT_BYTES);
    assert(evidence(&r,20,message,16)<0);
    assert(evidence(&r,20,message,sizeof(message)+1)<0);
    assert(!evidence(&r,20,message,sizeof(message)));
    assert(r.phase==VERIFIED && !r.attached && r.step==WAIT);
    assert(!matches(&r,text,sizeof(text)));
    keep(&r,message+16,LIMIT_BYTES);
    assert(r.phase==VERIFIED); /* Already verified. */
    keep(&r,text,3);
    assert(r.phase==WAITING && r.step==WAIT);
    slot.revision=18;
    assert(!evidence(&r,18,(u8 *)&slot,12));
    memcpy(message,&r.ticket,16);
    assert(!evidence(&r,19,message,16));
    memcpy(message,&r.ticket,16);
    assert(!evidence(&r,20,message,19));
    assert(r.phase==CONFLICT && r.step==WAIT);
    keep(&r,text,2);
    assert(r.phase==CONFLICT && r.step==WAIT);
}

int main(void) {
    owner(0);
    owner(1);
    u32 goal, known, n, expected;
    while (scanf("%u%u%u%u",&goal,&known,&n,&expected)==4) {
        struct edge edges[OFFERS];
        assert(goal<FACTS && n<=OFFERS);
        for (u32 i=0;i<n;i++) {
            u32 from,to;
            assert(scanf("%u%u",&from,&to)==2 && from<FACTS && to<FACTS);
            edges[i]=(struct edge){from,to};
        }
        assert(forward(goal,known,edges,n)==expected);
        assert(backward(goal,known,edges,n)==expected);
    }
    assert(feof(stdin));
}
