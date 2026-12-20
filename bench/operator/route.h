/* Two bounded implementations of harness.ganglion.Worker. The caller owns
 * the facts and effect table. Both return a 1-based offer index, or wait. */
enum { FACTS=8, OFFERS=8 };
struct edge { u8 from, to; };

static __attribute__((noinline)) u32 forward(u32 goal,u32 known,const struct edge *edges,u32 n) {
    u8 queue[FACTS], first[FACTS];
    u32 end=0, initial=known;
    if (known & (1u<<goal)) return 0;
    /* A virtual root preserves offer order across multiple known facts. */
    for (u32 at=0;at<=end;at++) {
        for (u32 i=0;i<n;i++) {
            u32 from=edges[i].from, to=edges[i].to;
            if (at ? from!=queue[at-1] : !(initial & (1u<<from))) continue;
            if (known & (1u<<to)) continue;
            u32 action=at ? first[at-1] : i+1;
            if (to==goal) return action;
            known|=1u<<to;
            queue[end]=to;
            first[end++]=action;
        }
    }
    return 0;
}

static __attribute__((noinline)) u32 backward(u32 goal,u32 known,const struct edge *edges,u32 n) {
    u32 reach=1u<<goal;
    if (known & reach) return 0;
    for (;;) {
        u32 next=reach;
        for (u32 i=0;i<n;i++) if (reach & (1u<<edges[i].to)) {
            u32 need=1u<<edges[i].from;
            if (known & need) return i+1;
            next|=need;
        }
        if (next==reach) return 0;
        reach=next;
    }
}
