#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint32_t u32;
#include "../../bench/operator/ganglion.h"

static struct g_sample observation(struct ganglion *g, u32 draw, u32 lag) {
    return (struct g_sample){g->generation,g->revision,g->event+1,(g->event+1)*250,
                             g->context,draw,draw+lag,1,1,0};
}

static u32 next(struct ganglion *g, u32 draw, u32 lag) {
    assert(g_step(g,observation(g,draw,lag),0));
    return g->result;
}

static struct ganglion trial(void) {
    struct ganglion g={0};
    assert(next(&g,81000,0)==G_WATCH);
    assert(next(&g,81000,0)==G_TRY);
    assert(g.pending && g.setting==1);
    return g;
}

static void partial(void) {
    struct ganglion g=trial();
    assert(next(&g,34000,55000)==G_PROBE);
    assert(!g.pending && g.setting==1);
    struct g_sample s=observation(&g,34000,55000);
    s.poll_us=55000;
    assert(g_step(&g,s,0) && g.result==G_INPUT);
    assert(next(&g,32000,500)==G_OK && g.setting==1);
    assert(next(&g,31000,22000)==G_PROBE);
    assert(next(&g,31000,22000)==G_REFER && g.setting==1);
}

static void undo(void) {
    struct ganglion g=trial();
    assert(next(&g,90000,0)==G_UNDO);
    assert(!g.pending && g.setting==0 && g.inhibited);
    assert(next(&g,91000,0)==G_PROBE);
    assert(next(&g,92000,0)==G_REFER);
    assert(next(&g,1000,0)==G_OK && !g.inhibited);
    g=trial();
    struct g_sample s=observation(&g,11000,0);
    s.graph_ok=0;
    assert(g_step(&g,s,0) && g.result==G_UNDO && !g.setting);
    assert(!g.costs[0][1].seen);
    g=trial();
    s=observation(&g,1000,0);
    s.fresh=0;
    assert(g_step(&g,s,0) && g.result==G_UNKNOWN && g.pending);
    s.event++;
    s.now_ms=g.until_ms;
    assert(g_step(&g,s,0) && g.result==G_EXPIRED && !g.setting);
    g=trial();
    s=observation(&g,1000,0);
    s.context=1;
    assert(g_step(&g,s,0) && g.result==G_EXPIRED && !g.setting);
}

static void learning(void) {
    struct ganglion g=trial();
    assert(next(&g,56000,0)==G_WATCH);
    assert(next(&g,56000,0)==G_TRY);
    assert(next(&g,28000,0)==G_KEPT);
    assert(next(&g,28000,0)==G_OK);
    struct ganglion other={0};
    memcpy(other.costs,g.costs,sizeof(g.costs));
    assert(next(&other,99000,0)==G_WATCH);
    assert(next(&other,99000,0)==G_RECALL && other.setting==2);
    assert(next(&other,23000,0)==G_KEPT);
    assert(other.costs[0][2].mean_us==26750);
    other=(struct ganglion){.context=1};
    memcpy(other.costs,g.costs,sizeof(g.costs));
    for (int i=0;i<20;i++) assert(next(&other,12000,0)==G_OK);
    assert(!other.setting);
    assert(next(&other,99000,0)==G_WATCH);
    assert(next(&other,99000,0)==G_TRY && other.setting==1);
}

static void stale(void) {
    struct ganglion g=trial();
    struct g_sample s=observation(&g,30000,0);
    g.generation++;
    struct ganglion snapshot=g;
    assert(!g_step(&g,s,0));
    s.generation++;
    s.revision--;
    assert(!g_step(&g,s,0));
    s.revision++;
    s.context=G_CONTEXTS;
    assert(!g_step(&g,s,0));
    s.context=0;
    s.latency_us=1;
    assert(!g_step(&g,s,0));
    assert(!memcmp(&g,&snapshot,sizeof(g)));
    s.latency_us=30000;
    assert(g_step(&g,s,0) && g.result==G_KEPT);
    assert(!g_step(&g,s,0) && g.costs[0][1].seen==1);
}

/* Replay from timings and observer freshness only. The setting and result
 * columns are expectations. Neither is supplied to the worker. */
static void replay(unsigned arm) {
    struct ganglion g={0};
    for (u32 event=1;event<=272;event++) {
        if (event==33) {
            struct ganglion fresh={.generation=2,.setting=arm=='f' ? 2u : 0u};
            if (arm=='g') memcpy(fresh.costs,g.costs,sizeof(g.costs));
            g=fresh;
        }
        if (event==59) g.generation++;
        struct g_sample s={.generation=g.generation,.revision=g.revision,.event=event};
        unsigned samples,age,setting,result;
        assert(scanf("%u%u%u%u%u%u%u%u",&s.now_ms,&s.draw_us,&s.latency_us,
                     &s.poll_us,&samples,&age,&setting,&result)==8);
        s.fresh=age!=UINT32_MAX;
        s.graph_ok=age<=1500;
        assert(g.setting==setting);
        assert(g_step(&g,s,event>32 && arm=='f'));
        assert(g.result==result);
    }
}

int main(void) {
    partial();
    undo();
    learning();
    stale();
    unsigned arm;
    while (scanf("%u",&arm)==1) replay(arm);
    assert(feof(stdin));
}
