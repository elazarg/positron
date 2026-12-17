/* Capabilities of the running logical CPU. No programming of the PMU. */
static struct {
    u32 version, general, general_width, fixed, fixed_width, tsc_khz;
    u32 interval_ms, calls_s, polls_s, changes_s, mean_us, max_us;
    u32 windows, page, graphics_us;
} perf;
static u32 calls, old_polls, old_changes, presses, history[3][60], seen[3];
static u64 epoch, sum_time, peak_time;
static u32 sampled;
static const u32 GAP=~0u;
static void detect(u64 clock) {
    u32 a,b,c,d;
    /* A rekey can start this same bank again. Drop the previous session. */
    perf=(__typeof__(perf)){.tsc_khz=clock};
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
        label(29,159,GREEN,"PAD POLLS / S");
        label(29,216,AMBER,"MEAN PAD TIME / US");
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
        label(29,283,SUB,"TSC / MHZ");
        number_at(29,299,2,5,WHITE,perf.tsc_khz/1000);
        label(175,283,SUB,"PEAK PAD TIME / US");
        label(321,283,SUB,"REPORT CHANGES / S");
        label(467,283,SUB,"MAP DRAW / US");
        number_at(467,299,2,9,WHITE,perf.graphics_us);
        if (perf.version) {
            label(29,339,BLUE,"PMU V");
            number_at(59,339,1,2,BLUE,perf.version);
            label(103,339,SUB,"GENERAL");
            number_at(153,339,1,3,WHITE,perf.general);
            label(178,339,SUB,"X");
            number_at(190,339,1,3,WHITE,perf.general_width);
            label(215,339,SUB,"BIT");
            label(275,339,SUB,"FIXED");
            number_at(311,339,1,3,WHITE,perf.fixed);
            label(336,339,SUB,"X");
            number_at(348,339,1,3,WHITE,perf.fixed_width);
            label(372,339,SUB,"BIT");
            label(464,339,AMBER,"CAPABILITY ONLY");
        } else label(29,339,AMBER,"INTEL PMU / NOT ENUMERATED");
    }
    if (perf.windows) number_at(332,72,1,8,BLUE,perf.interval_ms);
    else cells(332,72,1,SUB,"       -",8);
    graph(0,102,perf.calls_s,BLUE);
    graph(1,159,perf.polls_s,GREEN);
    graph(2,216,sampled ? perf.mean_us : GAP,AMBER);
    if (sampled) {
        number_at(175,299,2,9,WHITE,perf.max_us);
        number_at(321,299,2,5,WHITE,perf.changes_s);
    } else {
        cells(175,299,2,SUB,"        -",9);
        cells(321,299,2,SUB,"    -",5);
    }
}
static void meter(u64 now,u64 clock) {
    /* The first tick follows scene upload. Exclude the transfer delay. */
    if (!calls && !perf.windows) epoch=now;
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
    history[1][at]=perf.polls_s;
    history[2][at]=polls ? perf.mean_us : GAP;
}
static void live_counts(void) {
    u32 values[]={pad[3],pad[7],presses};
    for (int i=0;i<3;i++) if (seen[i]!=values[i]) {
        seen[i]=values[i];
        if (i==2) {
            number_at(465,496,1,4,BLUE,taps);
            number_at(527,496,1,4,GREEN,clicks);
            number_at(577,496,1,4,AMBER,usb_presses);
        }
        else if (!fields[THIRD][0]) number_at(i ? 799 : 660,470,1,10,SUB,values[i]);
    }
}
