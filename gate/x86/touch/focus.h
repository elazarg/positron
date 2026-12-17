/* Map targets are local and independent of remote drawing commands. */
static u32 device[16], usb_buttons, precise_reports, mode_error, requested_mode;
static u64 tap_until, stamp[9], age_drawn;
static u32 trace[9][5], previous_reports, previous_flips, pointer_source;
/* A controller report, independent of the local sampling windows. */
struct wifi_report {
    char now[21], evidence[45], utc[9], state[8];
};
static struct wifi_report *wifi;
static struct {
    u32 pin, held, commits, cancellations, samples, last_us, peak_us, slow;
    u32 armed, owner;
} focus;

static void reset_focus(void) {
    focus=(__typeof__(focus)){0};
    previous_reports=device[3];
    previous_flips=pointer_source=0;
    for (int j=0;j<9;j++) {
        stamp[j]=0;
        for (int i=0;i<5;i++) trace[j][i]=GAP;
    }
}
static void cancel(void) {
    if (focus.armed) focus.cancellations++;
    focus.armed=0;
    focus.owner=0;
}
static u32 hit(int x,int y) {
    int column=x>=487, left=23+464*column;
    if (x<left || x>=left+133 || y<108 || y>=312 || (y-108)%51>=44) return 0;
    return 1+4*column+(y-108)/51;
}
static const u32 *selected_map(void) {
    if (!focus.pin) return map_pixels;
    int id=focus.pin-1,x=23+464*(id/4),y=108+51*(id%4);
    copy((u8 *)stats_pixels,(u8 *)map_pixels,4*PIXELS);
    target=stats_pixels;
    color(BLUE);
    rect(x,y,133,1);
    rect(x,y+43,133,1);
    rect(x,y,2,44);
    rect(x+131,y,2,44);
    target=0;
    return stats_pixels;
}
static u32 age_ms(u64 now) {
    u64 t=stamp[focus.pin];
    if (!t) return GAP;
    u64 ms=(now-t)/perf.tsc_khz;
    return ms>=GAP ? GAP-1 : ms;
}
static void trace_age(u64 now) {
    age_drawn=now;
    if (!focus.pin || !stamp[focus.pin]) return;
    u32 age=age_ms(now);
    label(454,464,age>=2000 ? AMBER : SUB,age>=2000 ? "STALE" : "AGE  ");
    number_at(497,464,1,10,WHITE,age);
    label(561,464,SUB,"MS");
}
static void trace_panel(int reset) {
    static const char names[][24]={"","BLE / LINK 0-1","CPU / DISPATCHES/S",
        "USB MOUSE / REPORTS/S","KEYBOARD","DISPLAY / SWITCHES/S",
        "WI-FI","I2C / MEAN TIME US","PAD / POLLS/S"};
    u32 id=focus.pin;
    if (reset) {
        color(PANEL);
        rect(446,399,160,92);
        if (!id) {
            cells(454,409,2,WHITE,"SELECT",6);
            label(454,435,BLUE,"CLICK A DEVICE OR");
            label(454,447,BLUE,"PRESS 1-8 TO PIN");
            label(454,477,SUB,"LOCAL INPUT");
        } else {
            number_at(454,406,1,1,GREEN,id);
            label(467,406,WHITE,names[id]);
            label(454,477,SUB,id==6 ? "REPORT   0 CLEAR" : "LOCAL   0 CLEAR");
        }
    }
    if (!id) return;
    if (id==4) { label(454,434,SUB,"INVENTORY ONLY"); return; }
    if (id==6) {
        if (!wifi->now[0]) { label(454,434,SUB,"AWAITING WI-FI REPORT"); return; }
        cells(454,420,1,WHITE,wifi->now,20);
        int n=0;
        while (wifi->evidence[n]) n++;
        int cut=n;
        if (n>24) {
            for (cut=24;cut>0 && cut>=n-25 && wifi->evidence[cut]!=' ';cut--) {}
            if (!cut || cut<n-25) cut=24;
        }
        char saved=wifi->evidence[cut];
        wifi->evidence[cut]=0;
        cells(454,433,1,SUB,wifi->evidence,24);
        wifi->evidence[cut]=saved;
        cells(454,444,1,SUB,wifi->evidence+cut+(saved==' '),24);
        cells(454,460,1,BLUE,wifi->utc,8);
        label(508,460,SUB,"UTC");
        cells(536,460,1,WHITE,wifi->state,7);
        return;
    }
    label(555,477,focus.held ? AMBER : BLUE,focus.held ? "P LIVE" : "P HOLD");
    u32 peak=0;
    for (int i=0;i<5;i++) if (trace[id][i]!=GAP && trace[id][i]>peak) peak=trace[id][i];
    for (int i=0;i<5;i++) {
        u32 v=trace[id][i], h=v==GAP || !peak ? 0 : (u64)v*19/peak;
        int x=454+i*29;
        color(PANEL);
        rect(x,437,25,19-h);
        color(v==GAP ? EDGE : i==4 ? GREEN : BLUE);
        rect(x,456-h,25,1+h);
    }
    u32 last=trace[id][4];
    if (last==GAP) cells(454,421,1,AMBER,
        id==3 && device[0]==11 && !focus.held ? "DETACHED" : "NO SAMPLE",10);
    else number_at(454,421,1,10,WHITE,last);
    label(541,421,SUB,focus.held ? "ON HOLD  " : "5 WINDOWS");
    trace_age(ticks());
}
static void trace_sample(u64 now) {
    u32 v[]={GAP,link->phase[0]=='O',perf.calls_s,
        device[0]==2 ? ((u64)(device[3]-previous_reports)*1000+perf.interval_ms/2)/perf.interval_ms : GAP,
        GAP,((u64)(flips-previous_flips)*1000+perf.interval_ms/2)/perf.interval_ms,GAP,
        sampled && pad[0] ? perf.mean_us : GAP, pad[0] && sampled ? perf.polls_s : GAP};
    previous_reports=device[3];
    previous_flips=flips;
    for (int j=1;j<=8;j++) {
        if (focus.held && j==(int)focus.pin) continue;
        for (int i=0;i<4;i++) trace[j][i]=trace[j][i+1];
        trace[j][4]=perf.interval_ms>1500 ? GAP : v[j];
        if (trace[j][4]!=GAP) stamp[j]=now;
    }
    if (focus.held) return;
    focus.samples++;
    if (focus.pin) trace_panel(0);
}

/* Restore the pixels under the cursor from the clean cache. */
static void cursor(int erase) {
    if (!shown || perf.page || !pointer_source) return;
    int x=pad[4],y=pad[5];
    color(pad[6] || usb_buttons || tap_until ? GREEN : pointer_source==2 ? AMBER : BLUE);
    for (int i=-4;i<=4;i++) for (int axis=0;axis<2;axis++) {
        int a=x+(axis ? i : 0),b=y+(axis ? 0 : i);
        if (erase) ink=front[(b-TOP)*WIDTH+a-LEFT];
        rect(a,b,1,1);
    }
}
static void resume_trace(void) {
    if (!focus.held) return;
    for (int i=0;i<5;i++) trace[focus.pin][i]=GAP;
    stamp[focus.pin]=0;
    focus.held=0;
}
static void pick(u32 id) {
    u64 t=ticks();
    cancel();
    resume_trace();
    focus.pin=id;
    focus.commits++;
    if (!perf.page) { present(selected_map()); cursor(0); }
    trace_panel(1);
    __asm__ volatile("sfence" ::: "memory");
    focus.last_us=(ticks()-t)*1000/perf.tsc_khz;
    if (focus.last_us>focus.peak_us) focus.peak_us=focus.last_us;
    if (focus.last_us>=50000) focus.slow++;
}
static void move(u32 source,int dx,int dy,u32 button,int tap) {
    u32 *state=source==1 ? &pad[6] : &usb_buttons;
    u32 old=*state, other=source==1 ? usb_buttons : pad[6];
    if (wake()) { *state=button; cancel(); return; }
    cursor(1);
    pointer_source=source;
    int x=(int)pad[4]+dx,y=(int)pad[5]+dy;
    pad[4]=x<LEFT+4 ? LEFT+4 : x>=LEFT+WIDTH-4 ? LEFT+WIDTH-5 : x;
    pad[5]=y<TOP+4 ? TOP+4 : y>=TOP+HEIGHT-4 ? TOP+HEIGHT-5 : y;
    *state=button;
    if (!old && button) presses++;
    if (tap) {
        taps++;
        presses++;
        tap_until=ticks()+180ull*perf.tsc_khz;
    } else tap_until=0;
    u32 id=hit(pad[4],pad[5]);
    if (focus.armed && (focus.owner!=source || focus.armed!=id)) cancel();
    if (shown && !perf.page && id && !other && !(button&~1u)) {
        if (button && !old) { focus.armed=id; focus.owner=source; }
        if (tap || (!button && focus.armed)) {
            focus.armed=0;
            pick(id);
        }
    } else cancel();
    cursor(0);
}
static void pad_move(int dx,int dy,u32 button,int tap) {
    pad[3]++;
    move(1,dx,dy,button,tap);
}
