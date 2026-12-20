/* Esc lends the dashboard surface to the
 * receiver's local console. Only the console handles the typed bytes. */
#define positron dashboard
#include "observer.c"
#undef positron

/* A new upload can overwrite scene before validation. Retain only the
 * committed drawing in the unpublished pages already checked by panels(). */
_Static_assert(sizeof(struct backing)+sizeof(struct wifi_report) <= (PAGES-FIRST_PAGE)*4096,"saved drawing");
static u32 typing, pad_mode_before, had_mouse;

/* Action offset 17 is a complete progress edit. Validate the shape as well as
 * every field before touching either the public report or the dashboard. */
static int wifi_edit(u8 *data,u32 n) {
    if (!shown || !n || n>128 || text_batch(data,n,0)) return -1;
    static const char keys[][8]={"NOW ","NEXT ","DETAIL ","LOG "};
    struct wifi_report next={0};
    u32 pos=0, title=0;
    for (int i=0;i<4;i++) {
        u32 start=pos;
        if (!prefix(data+pos,n-pos,keys[i])) return -1;
        while (pos<n && data[pos]!='\n') pos++;
        u32 len=pos-start;
        if (i==0) {
            title=len-4;
            if (title>20) return -1;
            copy((u8 *)next.now,data+start+4,title);
        } else if (i==2) copy((u8 *)next.evidence,data+start+7,len-7);
        else if (i==3) {
            /* LOG hh:mm:ss WI-FI STATE / title */
            if (pos!=n || len<23+title || len>29+title) return -1;
            u8 *p=data+start+4;
            u32 state=len-22-title;
            if (!prefix(p+9,6,"WI-FI ") || !prefix(p+15+state,3," / ") ||
                !prefix(p+18+state,title,next.now)) return -1;
            for (int j=0;j<8;j++)
                if ((j==2 || j==5) ? p[j]!=':' : p[j]<'0' || p[j]>'9') return -1;
            if (p[0]>'2' || (p[0]=='2' && p[1]>'3') || p[3]>'5' || p[6]>'5') return -1;
            static const char states[][9]={"RUNNING ","PASSED ","BLOCKED ","FAILED ","UNKNOWN ","PAUSED "};
            int known=0;
            for (int j=0;j<6;j++) if (!states[j][state+1] && prefix(p+15,state+1,states[j])) known=1;
            if (!known) return -1;
            copy((u8 *)next.utc,p,8);
            copy((u8 *)next.state,p+15,state);
        }
        if (pos<n) pos++;
    }
    if (update_screen(9,data,n)) return -1;
    *wifi=next;
    if (focus.pin==6) trace_panel(1);
    return 0;
}
static void wifi_map(void) {
    if (!wifi->now[0]) return;
    target=map_pixels;
    cells(493,179,1,WHITE,wifi->now,20);
    cells(493,189,1,SUB,wifi->utc,8);
    label(547,189,SUB,"UTC");
    cells(571,189,1,SUB,wifi->state,7);
    target=0;
    if (!perf.page) { cursor(1); present(selected_map()); cursor(0); }
}

static int step(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    if (op==START) typing=0;
    if (op==REPORT && i==22 && n>=2) { put(data,typing); return 2; }
    if (op==REPORT && i==23 && n>=sizeof(*wifi)) {
        copy(data,(u8 *)wifi,sizeof(*wifi));
        return sizeof(*wifi);
    }
    if (typing && op==ACTION) return -1;
    if (op==ACTION && i==17) {
        if (wifi_edit(data,n)) return -1;
        wifi_map();
        return 0;
    }
    if (op==PAUSE && (shown || typing)) {
        if (wake()) return 0;
        if (typing) {
            typing=0; shown=1;
            pad[0]=pad_mode_before;
            copy(scene,cache->drawing,bytes);
            repaint();
            wifi_map();
            if (had_mouse && device[0]!=13) start_mouse();
        } else {
            pad_mode_before=pad[0];
            had_mouse=device[0]==1 || device[0]==2 || retry_at;
            dashboard(api,PAUSE,0,0,0);
            received=total=0;
            typing=1;
            color(0x071521); rect(0,0,960,520);
            color(PANEL); rect(204,126,552,282);
            color(BLUE); rect(204,126,552,2);
            label(228,155,BLUE,"P O S I T R O N   /   LOCAL INPUT");
            cells(228,185,3,WHITE,"LOCAL PAD",9);
            label(228,266,BLUE,"ESC   BACK TO DASHBOARD");
            label(228,292,SUB,"CTRL ALT DEL   LOCAL ONLY");
            label(228,355,SUB,"TEXT STAYS ON THIS MACHINE");
            api->type(0);
        }
        return 0;
    }
    int rc=dashboard(api,op,i,data,n);
    if (!rc && op==START) {
        wifi=(void *)(cache+1);
        *wifi=(struct wifi_report){0};
    }
    if (!rc && op==ACTION && i==11) {
        copy(cache->drawing,scene,bytes);
        wifi_map();
    }
    return rc;
}

int positron(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    int rc=step(api,op,i,data,n);
    if (shown) sync_inputs();
    if (dirty) cursor(0);
    return rc;
}
