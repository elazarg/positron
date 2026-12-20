/* Capabilities of the running logical CPU. No programming of the PMU. */
static struct {
    u32 version, general, general_width, fixed, fixed_width, tsc_khz;
    u32 interval_ms, calls_s, polls_s, changes_s, mean_us, max_us;
    u32 windows, page, graphics_us;
} perf;
static u32 calls, old_polls, old_changes, presses, history[3][60];
static u64 epoch, sum_time, peak_time, previous_tick, longest_gap;
static u32 last_edits, edit_rate, gap_us;
static u32 sampled;
static const u32 GAP=~0u;
static void detect(u64 clock) {
    u32 a,b,c,d;
    /* A rekey can start this same bank again. Drop the previous session. */
    perf=(__typeof__(perf)){.tsc_khz=clock};
    previous_tick=longest_gap=last_edits=edit_rate=gap_us=0;
    calls=old_polls=old_changes=sampled=sum_time=peak_time=0;
    for (int j=0;j<3;j++) for (int i=0;i<60;i++) history[j][i]=GAP;
    __asm__ volatile("cpuid" : "=a"(a),"=b"(b),"=c"(c),"=d"(d) : "a"(0),"c"(0));
    if (a<10 || b!=0x756e6547 || d!=0x49656e69 || c!=0x6c65746e) return;
    __asm__ volatile("cpuid" : "=a"(a),"=b"(b),"=c"(c),"=d"(d) : "a"(10),"c"(0));
    if (!(perf.version=a&255)) return;
    perf.general=(a>>8)&255;
    perf.general_width=(a>>16)&255;
    if (perf.version>1) {
        perf.fixed=d&31;
        perf.fixed_width=(d>>5)&255;
    }
}
static void graph(int j,int y,u32 value,u32 fg) {
    u32 top=0, valid=0;
    for (int i=0;i<60;i++) {
        u32 v=history[j][i];
        if (v==GAP) continue;
        if (v>top) top=v;
        valid++;
    }
    if (!perf.windows || value==GAP) cells(29,y+17,2,SUB,"         -",10);
    else number_at(29,y+17,2,10,WHITE,value);
    if (valid) number_at(549,y,1,10,SUB,top);
    else cells(549,y,1,SUB,"         -",10);
    for (int i=0;i<60;i++) {
        u32 v=history[j][(perf.windows+i)%60];
        int h=v!=GAP && top ? (u64)v*28/top : 0;
        int x=191+i*7;
        color(PANEL);
        rect(x,y+11,5,29-h);
        color(v==GAP ? EDGE : fg);
        rect(x,y+40-h,5,1+h);
        if (i==59 && v!=GAP) {
            color(WHITE);
            rect(x,y+40-h,5,1);
        }
    }
}
static void performance(int first) {
    if (first) {
        color(PANEL);
        rect(13,53,616,314);
        cells(29,68,2,WHITE,"PERFORMANCE",11);
        label(191,72,SUB,"LAST 60 SAMPLES");
        label(386,72,SUB,"MS / SAMPLE");
        color(BLUE);
        rect(529,65,80,21);
        color(PANEL);
        rect(530,66,78,19);
        label(536,72,BLUE,"TAB  /  MAP");
        label(29,102,BLUE,"DISPATCHES / S");
        label(29,159,GREEN,"CONTROLLER EDITS / S");
        label(29,216,AMBER,"LONGEST LOOP GAP / US");
        for (int i=0;i<3;i++) {
            int y=102+57*i;
            label(514,y,SUB,"PEAK");
            color(EDGE);
            rect(191,y+3,313,1);
            for (int x=191;x<=611;x+=70) rect(x-1,y+11,1,30);
            color(i==0 ? BLUE : i==1 ? GREEN : AMBER);
            rect(19,y,3,31);
        }
        color(EDGE);
        rect(29,270,580,1);
        rect(29,324,580,1);
        for (int x=164;x<600;x+=146) rect(x,283,1,30);
        label(29,283,SUB,"VIEW SWITCHES");
        label(175,283,SUB,"LAST SWITCH / MS");
        label(321,283,SUB,"TOTAL EDITS");
        label(467,283,SUB,"MAP DRAW / MS");
        label(29,339,SUB,"A LONG GAP MEANS THE DASHBOARD WAITED LONGER TO HANDLE INPUT.");
    }
    number_at(29,299,2,9,WHITE,flips);
    if (flips) number_at(175,299,2,9,WHITE,(flip_us+500)/1000);
    else cells(175,299,2,SUB,"        -",9);
    number_at(321,299,2,9,WHITE,edits);
    number_at(467,299,2,9,WHITE,(perf.graphics_us+500)/1000);
    if (perf.windows) number_at(332,72,1,8,BLUE,perf.interval_ms);
    else cells(332,72,1,SUB,"       -",8);
    graph(0,102,perf.calls_s,BLUE);
    graph(1,159,edit_rate,GREEN);
    graph(2,216,gap_us,AMBER);
}
static void meter(u64 now,u64 clock) {
    /* The first tick follows scene upload. Exclude the transfer delay. */
    if (!calls && !perf.windows) epoch=now;
    if (previous_tick && now-previous_tick>longest_gap) longest_gap=now-previous_tick;
    previous_tick=now;
    calls++;
    u64 elapsed=now-epoch;
    if (elapsed<clock*1000) return;
    u32 polls=pad[7]-old_polls;
    sampled=polls;
    perf.interval_ms=elapsed/clock;
    perf.calls_s=(u64)calls*1000/perf.interval_ms;
    perf.polls_s=(u64)polls*1000/perf.interval_ms;
    perf.changes_s=(u64)(pad[3]-old_changes)*1000/perf.interval_ms;
    perf.mean_us=polls ? sum_time*1000/clock/polls : 0;
    perf.max_us=peak_time*1000/clock;
    old_polls=pad[7];
    old_changes=pad[3];
    sum_time=peak_time=calls=0;
    epoch=now;
    u32 at=perf.windows++%60;
    history[0][at]=perf.calls_s;
    history[1][at]=edit_rate=(u64)(edits-last_edits)*1000/perf.interval_ms;
    u64 gap=longest_gap/clock;
    history[2][at]=gap_us=gap>GAP/1000 ? GAP-1 : longest_gap*1000/clock;
    longest_gap=0;
    last_edits=edits;
}
