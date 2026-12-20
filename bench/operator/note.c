/* An optional page on the generation 13 dashboard. Esc on the map still
 * belongs to the private pad. Only N enters this separate note editor. */
#include "touch/workspace.c"
#include "revision.h"

enum { COLS=30, LINES=5, RECORDS=160 };
struct notebook {
    struct request job;
    u32 open, connections, size, at;
    u8 text[LIMIT_BYTES];
    u64 first;
    u32 elapsed[RECORDS], edits, samples, gap_ms, span_ms;
};
_Static_assert(3*PIXELS*4+CAPACITY+128+sizeof(struct notebook)
               <=(PAGES-FIRST_PAGE)*4096,"notebook storage");
static struct notebook *book;

static void status_line(void) {
    struct request *r=&book->job;
    const char *now="LOCAL DRAFT", *next="KEEP EDITING";
    if (r->phase==WAITING) {
        now="COPY REQUESTED";
        next=r->step ? "AWAIT PEER CLAIM" : r->attached ? "WAIT FOR SPACE" : "WAIT FOR PEER";
    } else if (r->phase==SENT) {
        now="OUTCOME UNKNOWN";
        next="CHECK REVISION";
    } else if (r->phase==CONFLICT) {
        now="COPY DIFFERS";
        next="CHECK PEER FOLDER";
    } else if (r->phase==VERIFIED) {
        now="COPY VERIFIED";
        if (!matches(r,book->text,book->size)) next="EDITS UNSAVED";
    } else if (r->ticket.folder) next="TAB TO KEEP A COPY";
    cells(660,85,2,WHITE,now,22);
    cells(660,178,2,WHITE,next,22);
    cells(660,126,1,SUB,r->ticket.folder ? "PAIRED PEER  /  FOLDER" : "NO FOLDER ATTACHED",44);
    if (r->ticket.revision) number_at(857,126,1,8,WHITE,r->ticket.revision);
    cells(439,72,1,BLUE,r->worker ? "WORKER  B  /  BACKWARD" : "WORKER  A  /  FORWARD",25);
}

static u32 advance(u32 at,u8 ch) {
    return ch=='\n' ? at+COLS-at%COLS : at+1;
}
static void glyph(u32 at,u8 ch) {
    char s[]={(char)ch,0};
    cells(49+at%COLS*18,124+at/COLS*33,3,WHITE,s,1);
}
static void caret(u32 ink) {
    color(ink);
    rect(49+book->at%COLS*18,147+book->at/COLS*33,15,2);
}
static void capacity(void) {
    number_at(511,299,1,3,WHITE,book->size);
    cells(49,299,1,AMBER,book->size==LIMIT_BYTES || book->at==COLS*LINES-1 ?
          "FULL  /  BACKSPACE TO EDIT" : "IN MEMORY",30);
}
static void open_note(struct service *api) {
    pad_mode_before=pad[0];
    had_mouse=device[0]==1 || device[0]==2;
    dashboard(api,PAUSE,0,0,0);
    received=total=0;
    book->open=1;
    color(PANEL);
    rect(LEFT,TOP,WIDTH,HEIGHT);
    rect(274,16,299,18);
    rect(660,83,268,59);
    rect(660,175,268,38);
    label(281,21,BLUE,"NOTE   /   ESC  BACK TO DASHBOARD");
    cells(29,68,2,WHITE,"NOTE",4);
    label(102,72,SUB,"LOCAL WORKSPACE");
    color(EDGE);
    rect(29,100,580,1);
    rect(29,321,580,1);
    label(534,299,SUB,"/ 112 BYTES");
    label(29,340,BLUE,"TAB   KEEP THIS COPY ON PAIRED PEER");
    label(343,340,SUB,"`   CHANGE WORKER     ESC   DASHBOARD");
    for (u32 at=0,j=0;j<book->size;j++) {
        u8 ch=book->text[j];
        if (ch!='\n') glyph(at,ch);
        at=advance(at,ch);
    }
    caret(GREEN);
    capacity();
    status_line();
}

static void edit(u32 ch) {
    struct request *r=&book->job;
    u32 n=book->size;
    if (ch=='\t') keep(r,book->text,n);
    else if (ch=='`') { r->worker^=1; decide(r); }
    else {
        u64 start=ticks();
        caret(PANEL);
        if (ch=='\b' && n) {
            u32 at=0;
            for (u32 j=0;j<n-1;j++) at=advance(at,book->text[j]);
            book->size--;
            book->at=at;
            glyph(at,' ');
        } else if (n<LIMIT_BYTES && (ch=='\n' || (ch>=32 && ch<=126)) &&
                   advance(book->at,ch)<COLS*LINES) {
            if (ch!='\n') glyph(book->at,ch);
            book->at=advance(book->at,ch);
            book->text[book->size++]=ch;
        }
        caret(GREEN);
        capacity();
        if (r->phase==VERIFIED) status_line();
        __asm__ volatile("sfence" ::: "memory");
        if (book->size!=n && book->edits<RECORDS) {
            u64 done=ticks();
            if (!book->edits) book->first=start;
            book->elapsed[book->edits++]=(done-start)*1000/perf.tsc_khz;
            book->span_ms=(done-book->first)/perf.tsc_khz;
        }
        return;
    }
    status_line();
}

static void note_tick(void) {
    u64 now=ticks();
    u32 before=perf.windows;
    meter(now,perf.tsc_khz);
    if (before!=perf.windows) {
        trace_sample(now);
        book->samples++;
        if (perf.interval_ms>book->gap_ms) book->gap_ms=perf.interval_ms;
    } else if (focus.pin && now-age_drawn>=perf.tsc_khz*250) trace_age(now);
    connection();
}

int note_entry(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    if (op==START) {
        int rc=positron(api,op,i,data,n);
        if (rc) return rc;
        book=(void *)((u8 *)(front+PIXELS)+CAPACITY+128);
        for (u32 j=0;j<sizeof(*book);j++) ((u8 *)book)[j]=0;
        return 0;
    }
    struct request *r=&book->job;
    if (r->attached && (link->phase[0]!='O' || link->connections!=book->connections)) {
        r->attached=r->offered=0;
        decide(r);
        if (book->open) status_line();
    }
    if (op==REPORT) {
        if (i==22 && book->open && n>=2) { put(data,2); return 2; }
        if (i==24 && n>=28) {
            copy(data,(const u8 *)"REV1",4);
            copy(data+4,(u8 *)r,24);
            return 28;
        }
        if (i==25 && r->step==APPEND && n>=r->size) {
            copy(data,r->frozen,r->size);
            return r->size;
        }
        if (i==26 && n>=16) { copy(data,(u8 *)&book->edits,16); return 16; }
        if (i>=27 && i<27+RECORDS/32 && n>=128) {
            copy(data,(u8 *)(book->elapsed+32*(i-27)),128);
            return 128;
        }
    }
    if (op==ACTION && i>=18 && i<=20) {
        if (evidence(r,i,data,n)) return -1;
        book->connections=link->connections;
        if (book->open) status_line();
        return 0;
    }
    if (book->open) {
        if (op==ACTION) return -1;
        if (op==TICK) note_tick();
        if (op==KEY) edit(i);
        if (op==PAUSE) { book->open=0; typing=1; }
        else if (op!=REPORT) return 0;
    } else if (op==KEY && shown && (i=='n' || i=='N')) {
        if (!wake()) open_note(api);
        return 0;
    }
    return positron(api,op,i,data,n);
}

/* As in the original disconnected trial, QEMU has no physical USB mouse. */
u32 wired(u64 base,u32 command,u32 *state) {
    (void)base; (void)command;
    state[0]=0;
    return 0;
}
