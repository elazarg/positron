/* The owner alone binds a destination, takes a copy and accepts evidence.
 * Only a local Keep authorizes publication. No editor buffer is a report. */
#include "route.h"
enum { IDLE, WAITING, SENT, VERIFIED, CONFLICT };
enum { LIMIT_BYTES=112 };
enum { WAIT=0, APPEND, CHECK };
enum { DRAFT, ATTEMPT, COPY };
struct proposal { u64 folder; u32 revision, epoch; };
struct request {
    struct proposal ticket;
    u32 step, phase, worker, offered, size, attached;
    u8 frozen[LIMIT_BYTES];
};
_Static_assert(sizeof(struct proposal)==16,"revision ticket");
_Static_assert(__builtin_offsetof(struct request,worker)==24,"public revision fields");

static int same(const u8 *a,const u8 *b,u32 n) {
    for (u32 j=0;j<n;j++) if (a[j]!=b[j]) return 0;
    return 1;
}

static void decide(struct request *r) {
    static const struct edge choices[]={{DRAFT,ATTEMPT},{ATTEMPT,COPY}};
    r->ticket.epoch++;
    r->step=WAIT;
    if (r->phase!=WAITING && r->phase!=SENT) return;
    if (r->phase==WAITING) r->ticket.revision=r->offered;
    u32 known=1u<<(r->phase==SENT ? ATTEMPT : DRAFT);
    u32 n=r->attached && (r->offered || r->phase==SENT) ? 2 : 0;
    r->step=r->worker ? backward(COPY,known,choices,n) : forward(COPY,known,choices,n);
}

static int matches(struct request *r,const u8 *text,u32 n) {
    return n==r->size && same(text,r->frozen,n);
}
static void keep(struct request *r,const u8 *text,u32 n) {
    if (!r->ticket.folder || !n || n>LIMIT_BYTES || r->phase==SENT || r->phase==WAITING ||
        r->phase==CONFLICT || (r->phase==VERIFIED && matches(r,text,n))) return;
    copy(r->frozen,text,n);
    r->size=n;
    r->phase=WAITING;
    decide(r);
}

/* A report is read-only. The peer must claim its ticket before publishing.
 * From then on, only the exact issued revision may be checked, even after
 * link loss, a later head or a different worker taking over. */
static int evidence(struct request *r,u32 action,const u8 *p,u32 n) {
    struct proposal *t=&r->ticket;
    if (action==18) {
        if (n!=12) return -1;
        struct proposal offer;
        copy((u8 *)&offer,p,12);
        if (!offer.folder || offer.revision>99999999 ||
            (t->folder && t->folder!=offer.folder)) return -1;
        t->folder=offer.folder;
        r->offered=offer.revision;
        r->attached=1;
    } else {
        if (n<16 || !same(p,(u8 *)t,16)) return -1;
        if (action==19 && r->step==APPEND && n==16) r->phase=SENT;
        else if (action==20 && r->step==CHECK && n>16 && n<=16+LIMIT_BYTES) {
            r->phase=matches(r,p+16,n-16) ? VERIFIED : CONFLICT;
            r->attached=r->offered=0;
        } else return -1;
    }
    decide(r);
    return 0;
}
