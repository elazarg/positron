/* QEMU fixture only. Retain the complete generation 13 input/display owner.
 * Local G, C or F starts a paced edit stream with synthetic service costs.
 * No host requests drive its timing, actions or decisions. */
#include "touch/workspace.c"
#include "ganglion.h"

enum { WARM=32, RUN=240, EVENTS=WARM+RUN, PAGE=30, G_DONE=G_INPUT+1 };
struct record {
    u32 elapsed_ms, draw_us, latency_us, poll_us;
    u32 samples, age_ms, setting, result;
};
struct experiment {
    struct ganglion workers[2];
    u32 active;
    u32 arm, committed, changes, probes, stale, duplicates, peak_us, notices;
    u64 begin;
    struct record log[EVENTS];
};
_Static_assert(3*PIXELS*4+CAPACITY+128+sizeof(struct experiment)
               <=(PAGES-FIRST_PAGE)*4096,"demo storage");
static struct experiment *lab;

static void notice(u32 result) {
    static const char messages[][84]={
        "NOW LOCAL EDITS\nNEXT WATCH COST\nDETAIL GRAPH FRESH AND INPUT ON TIME",
        "NOW SLOW DRAW\nNEXT CHECK AGAIN\nDETAIL INPUT MISSED 50 MS",
        "NOW REDUCING REDRAWS\nNEXT MEASURE AGAIN\nDETAIL EXPECT LOWER DRAW COST",
        "NOW REUSING SETTING\nNEXT VERIFY COST\nDETAIL PREVIOUSLY MET DEADLINE",
        "NOW INPUT RECOVERED\nNEXT WATCH COST\nDETAIL DRAW COST FELL AND GRAPH FRESH",
        "NOW INPUT STILL LATE\nNEXT TIME INPUT\nDETAIL CHECK A SECOND CAUSE",
        "NOW NEED ADVICE\nNEXT KEEP EDITING\nDETAIL INPUT STILL LATE AFTER PROBE",
        "NOW UNKNOWN\nNEXT CHECK OBSERVER\nDETAIL NO FRESH SAMPLE",
        "NOW RESTORED\nNEXT REVIEW TRIAL\nDETAIL DRAW OR GRAPH CHECK FAILED",
        "NOW TRIAL EXPIRED\nNEXT CHECK OBSERVER\nDETAIL OLD SETTING RESTORED",
        "NOW FIXED SETTING\nNEXT KEEP EDITING\nDETAIL REFERENCE RUN",
        "NOW INPUT DELAY\nNEXT REVIEW INPUT\nDETAIL INPUT STAGE EXCEEDS 50 MS",
        "NOW DEMO FINISHED\nNEXT REVIEW TRACE\nDETAIL 272 LOCAL EDITS"
    };
    u32 n=0;
    const u8 *msg=(const u8 *)messages[result];
    while (msg[n]) n++;
    if (!text_batch(msg,n,0)) { text_batch(msg,n,1); lab->notices++; }
}

/* The delay belongs to the fixture. The worker receives only measurements. */
static void cost(u32 ms_cost) {
    u64 start=ticks();
    while (ticks()-start<ms_cost*(u64)perf.tsc_khz) __asm__ volatile("pause");
}
static u32 micros(u64 start) { return (ticks()-start)*1000/perf.tsc_khz; }

static void commit_edit(u32 id) {
    if (id!=lab->committed+1) { lab->duplicates++; return; }
    number_at(885,68,1,4,WHITE,id);
    __asm__ volatile("sfence" ::: "memory");
    lab->committed=id;
}

static void edit(u32 id) {
    struct ganglion *g=&lab->workers[lab->active];
    if (id==WARM+1) {
        /* The new task keeps only the table in the retained arm. */
        struct ganglion next={.generation=2,.setting=lab->arm=='f' ? 2u : 0u};
        if (lab->arm=='g') copy((u8 *)next.costs,(u8 *)g->costs,sizeof(next.costs));
        *g=next;
    }
    u32 fixed=id>WARM && lab->arm=='f', old=g->result, level=g->setting;
    u32 load=id<=WARM ? 28 : id<=WARM+24 ? 1 : 26;
    u64 start=ticks();
    for (u32 i=0;i<(4u>>level);i++) {
        trace_age(ticks());
        cost(load);
    }
    u32 draw=micros(start);
    u64 poll=ticks();
    if (id>WARM+26 && id<=WARM+34) cost(55);
    u32 delay=old==G_PROBE ? micros(poll) : 0;
    if (old==G_PROBE) lab->probes++;
    commit_edit(id);
    u32 latency=micros(start);

    u32 age=age_ms(ticks()), now=(ticks()-lab->begin)/perf.tsc_khz;
    struct g_sample s={g->generation,g->revision,id,now,perf.page,draw,latency,
        !focus.held && age!=GAP,age<=1500,delay};
    if (id==WARM+27) {
        /* Replace the decision worker between the edit and its observation.
         * The retained state and input owner survive. Deliver the late copy. */
        lab->active=1;
        lab->workers[1]=*g;
        g=&lab->workers[1];
        g->generation++;
        commit_edit(id); /* Replay the unacknowledged edit against the owner. */
        if (!g_step(g,s,fixed)) lab->stale++;
        s.generation=g->generation;
    }
    u64 begin=ticks();
    g_step(g,s,fixed);
    u32 spent=micros(begin);
    if (spent>lab->peak_us) lab->peak_us=spent;
    if (level!=g->setting) lab->changes++;
    lab->log[id-1]=(struct record){now,draw,latency,delay,focus.samples,age,level,g->result};
    if (id==EVENTS) notice(G_DONE);
    else if (id==1 || id==WARM+1 || g->result!=old) notice(g->result);
}

int ganglion_entry(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    if (op==REPORT && i>=PAGE && i<PAGE+EVENTS/4 && n>=128) {
        copy(data,(u8 *)&lab->log[(i-PAGE)*4],128);
        return 128;
    }
    if (op==REPORT && i==24 && n>=32) { copy(data,(u8 *)&lab->arm,32); return 32; }
    int rc=positron(api,op,i,data,n);
    if (!rc && op==START) {
        lab=(void *)((u8 *)(front+PIXELS)+CAPACITY+128);
        for (u32 j=0;j<sizeof(*lab);j++) ((u8 *)lab)[j]=0;
    }
    if (op==KEY && shown && focus.pin==2 && !lab->arm) {
        if (i>='A' && i<='Z') i+=32;
        if (i=='g' || i=='c' || i=='f') {
            lab->arm=i;
            lab->begin=ticks();
            label(811,68,BLUE,"DEMO EDIT");
        }
    }
    if (op==TICK && shown && lab->arm && lab->committed<EVENTS &&
        ticks()-lab->begin>=(lab->committed+1)*250*api->clock)
        edit(lab->committed+1);
    return rc;
}

/* QEMU has no physical wired mouse. The guest uses keyboard input only. */
u32 wired(u64 base,u32 command,u32 *state) {
    (void)base; (void)command;
    state[0]=0;
    return 0;
}
