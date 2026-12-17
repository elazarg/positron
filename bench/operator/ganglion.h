/* One CPU decision per completed observation. No clocks, device access,
 * allocation, host calls or workload schedule. The owner supplies u32. */
enum g_result { G_OK, G_WATCH, G_TRY, G_RECALL, G_KEPT, G_PROBE, G_REFER,
                G_UNKNOWN, G_UNDO, G_EXPIRED, G_FIXED, G_INPUT };
enum { G_LIMIT_US=50000, G_CONTEXTS=4, G_SETTINGS=3 };
struct g_cost { u32 seen, mean_us, late; };
struct ganglion {
    struct g_cost costs[G_CONTEXTS][G_SETTINGS];
    u32 generation, revision, event, setting, context, slow, result;
    u32 pending, previous, before_us, until_ms, inhibited, checked_ms;
};
struct g_sample {
    u32 generation, revision, event, now_ms, context;
    u32 draw_us, latency_us, fresh, graph_ok, poll_us;
};

static u32 g_restore(struct ganglion *g, u32 result) {
    g->setting=g->previous;
    g->revision++;
    g->pending=g->slow=0;
    g->inhibited=1;
    return result;
}

static u32 g_decide(struct ganglion *g, struct g_sample s, int fixed) {
    if (g->pending && (int)(s.now_ms-g->until_ms)>=0)
        return g_restore(g,G_EXPIRED);
    if (s.context!=g->context) {
        g->context=s.context;
        g->slow=g->inhibited=0;
        g->result=G_UNKNOWN;
        if (g->pending) return g_restore(g,G_EXPIRED);
    }
    if (!s.fresh) {
        g->slow=0;
        return G_UNKNOWN;
    }
    if (!s.graph_ok) {
        g->slow=0;
        return g->pending ? g_restore(g,G_UNDO) : G_UNKNOWN;
    }
    if (fixed) return G_FIXED;

    /* Test the local prediction separately from end-to-end recovery. */
    u32 testing=g->pending;
    if (testing) {
        if (s.draw_us>=g->before_us-g->before_us/5) return g_restore(g,G_UNDO);
        g->pending=0;
    }
    struct g_cost *row=g->costs[s.context], *c=&row[g->setting];
    c->mean_us=c->seen ? (u32)((3ull*c->mean_us+s.draw_us)/4) : s.draw_us;
    c->seen++;
    if (s.latency_us<G_LIMIT_US) {
        g->inhibited=g->slow=0;
        return testing ? G_KEPT : G_OK;
    }
    c->late++;
    /* An independent delay can survive a successful reduction. Request
     * one input timing before deferring the unresolved part. */
    if (g->inhibited || g->setting==G_SETTINGS-1 || s.draw_us<G_LIMIT_US ||
        s.latency_us-s.draw_us>=G_LIMIT_US) {
        g->slow=0;
        if (g->result==G_PROBE) {
            g->checked_ms=s.now_ms;
            return s.poll_us>=G_LIMIT_US ? G_INPUT : G_REFER;
        }
        if ((g->result==G_INPUT || g->result==G_REFER) && s.now_ms-g->checked_ms<1000)
            return g->result;
        return G_PROBE;
    }
    if (++g->slow<2) return G_WATCH;
    g->slow=0;
    u32 best=g->setting+1, cost=G_LIMIT_US;
    for (u32 i=best;i<G_SETTINGS;i++) {
        struct g_cost learned=row[i];
        if (learned.seen>=2 && learned.late<=learned.seen/10 && learned.mean_us<cost) {
            best=i;
            cost=learned.mean_us;
        }
    }
    g->previous=g->setting;
    g->before_us=s.draw_us;
    g->until_ms=s.now_ms+1000;
    g->pending=1;
    g->revision++;
    g->setting=best;
    return best>g->previous+1 ? G_RECALL : G_TRY;
}

/* The single owner calls this at commit, including after a worker change.
 * Stale observations must never advance the trial or teach the table. */
static int g_step(struct ganglion *g, struct g_sample s, int fixed) {
    if (s.generation!=g->generation || s.revision!=g->revision ||
        s.event<=g->event || s.context>=G_CONTEXTS || g->setting>=G_SETTINGS ||
        (s.fresh && s.draw_us>s.latency_us)) return 0;
    g->event=s.event;
    g->result=g_decide(g,s,fixed);
    return 1;
}
