/* Exercise the actual slot reader and selector with signed fixtures.
 * No firmware entry, disk, image execution or real UEFI services. */
#include <assert.h>
#include <setjmp.h>
#include <string.h>
#define RESCUE_BYTES 1536
#include "manager.c"
#include "fixtures.h"

static u8 arena[FILE_BYTES];
static struct loaded child;
static struct file mock;
static jmp_buf started;
static u32 offset, writes, flushes, readbacks, released;
enum fault { OK, ESCAPE, READ_ONLY, SHORT_WRITE, FLUSH_FAIL, NO_EFFECT,
             BAD_READBACK, CHANGED, LOAD_FAIL, WRONG_DEVICE };
static enum fault fault;

static u64 root(struct volume *v,struct file **file) {
    assert(v==volume);
    *file=&mock;
    return 0;
}
static u64 open_at(struct file *f,struct file **file,const u16 *name,u64 mode,u64 attr) {
    assert(f==&mock && name==update && (mode==1 || mode==3) && !attr);
    if (mode==3 && fault==READ_ONLY) return 1;
    *file=&mock;
    return 0;
}
static u64 close_file(struct file *f) {
    assert(f==&mock);
    return 0;
}
static u64 seek(struct file *f,u64 pos) {
    assert(f==&mock && pos<sizeof(arena));
    offset=pos;
    return 0;
}
static u64 read_at(struct file *f,u64 *n,void *data) {
    assert(f==&mock && *n<=sizeof(arena)-offset);
    memcpy(data,arena+offset,*n);
    if (writes && *n==512 && offset==(1+ticket.slot)*512) {
        assert(flushes==1);
        readbacks++;
        if (fault==BAD_READBACK) ((u8 *)data)[0]=1;
    }
    return 0;
}
static u64 write_at(struct file *f,u64 *n,const void *data) {
    assert(f==&mock && *n==512 && empty(data,512));
    assert(ticket.kind==TRIAL_BOOT && offset==(1+ticket.slot)*512);
    assert(!writes);
    writes++;
    if (fault==SHORT_WRITE) *n=511;
    else if (fault!=NO_EFFECT) memcpy(arena+offset,data,*n);
    return 0;
}
static u64 flush(struct file *f) {
    assert(f==&mock && writes==1 && !flushes);
    flushes++;
    return fault==FLUSH_FAIL;
}
static struct file mock={
    .open=open_at,.close=close_file,.seek=seek,.read=read_at,
    .write=write_at,.flush=flush
};
static u64 handle(void *image,const struct guid *id,void **out) {
    assert(image==&child && id==&loaded_id);
    *out=&child;
    return 0;
}
static u64 load(u8 policy,void *owner,const u8 *source,void *data,u64 n,void **out) {
    assert(!policy && owner==parent && source==child_path && data==current);
    assert(n==ticket.length && n==sizeof(image_a));
    assert(same(data,ticket.slot ? image_b : image_a,n));
    if (ticket.kind==TRIAL_BOOT && fault==LOAD_FAIL) return 1;
    if (ticket.kind==TRIAL_BOOT && fault==CHANGED) arena[512*(1+ticket.slot)]++;
    child.device=(ticket.kind==TRIAL_BOOT && fault==WRONG_DEVICE) ? 0 : device;
    *out=&child;
    return 0;
}
static u64 unload(void *image) {
    assert(image==&child);
    released++;
    return 0;
}
static u64 start(void *image,u64 *size,u16 **message) {
    assert(image==&child && !size && !message);
    assert(child.options==&ticket && child.options_size==sizeof(ticket));
    if (ticket.kind==TRIAL_BOOT) {
        assert(writes==1 && flushes==1 && readbacks==1);
        assert(empty(arena+512*(1+ticket.slot),512));
    }
    longjmp(started,1);
}
static u64 escape(struct input *input,u16 *key) {
    assert(input==system->input && fault==ESCAPE);
    key[0]=23;
    return 0;
}
static u64 stall(u64 duration) {
    (void)duration;
    assert(0);
    return 1;
}
static void records(const u8 *a,const u8 *b) {
    memset(arena+512,0,1024);
    if (a) copy(arena+512,a,512);
    if (b) copy(arena+1024,b,512);
}
static void choose(enum fault issue,const u8 *expected) {
    static struct input keyboard={.read=escape};
    system->input=issue==ESCAPE ? &keyboard : 0;
    fault=issue;
    writes=flushes=readbacks=released=0;
    ticket=(struct ticket){0};
    if (!setjmp(started)) {
        if (slots()) select_slot();
        assert(!expected && !writes); /* caller will try the base */
    } else {
        assert(expected && ticket.sequence==number(expected+8));
        assert(ticket.slot==number(expected+16) && ticket.kind==number(expected+20));
        assert(same(ticket.binding,marker_hash,32));
    }
}

int main(void) {
    struct volume storage={.open=root};
    struct services bs={.handle=handle,.load=load,.unload=unload,.start=start,.stall=stall};
    struct system_table st={.bs=&bs};
    volume=&storage;
    device=&storage;
    system=&st;
    /* One USB node, MBR partition 1 and an end node. */
    path_size=52;
    store32(path,0x00060503);
    store32(path+6,0x002a0104);
    store32(path+10,1); store32(path+14,2048);
    store32(path+22,120124608); store32(path+30,0x13572468);
    path[46]=path[47]=1;
    store32(path+48,0x0004ff7f);
    copy(arena,label,512);
    copy(arena+FILE_BYTES-512,label,512);
    copy(arena+payload(0),image_a,sizeof(image_a));
    copy(arena+payload(1),image_b,sizeof(image_b));

    choose(OK,0);
    records(keep_a,0); choose(OK,keep_a);
    records(keep_a,keep_b); choose(OK,keep_b);
    records(tie_a,keep_b); choose(OK,0);
    records(0,trial_b); choose(READ_ONLY,0);
    records(keep_a,trial_b); choose(ESCAPE,0);
    arena[0]^=1; choose(OK,0); arena[0]^=1;
    arena[FILE_BYTES-1]^=1; choose(OK,0); arena[FILE_BYTES-1]^=1;
    arena[1024+511]^=1; choose(OK,keep_a); arena[1024+511]^=1;
    arena[1024+56]^=1; choose(OK,keep_a); arena[1024+56]^=1;
    arena[payload(1)]^=1; choose(OK,keep_a); arena[payload(1)]^=1;
    choose(OK,trial_b); choose(OK,keep_a);
    records(trial_a,keep_b); choose(OK,trial_a); choose(OK,keep_b);
    records(trial_a,trial_b);
    arena[payload(0)]^=1; choose(OK,0); arena[payload(0)]^=1;
    for (enum fault issue=READ_ONLY;issue<=WRONG_DEVICE;issue++) {
        records(keep_a,trial_b);
        choose(issue,keep_a);
        assert(released==(issue!=LOAD_FAIL));
        assert(same(arena+512,keep_a,512));
        assert(writes==(issue>=SHORT_WRITE && issue<=BAD_READBACK));
    }
    return 0;
}
