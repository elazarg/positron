/* Exercise the real transfer boundary with a scripted endpoint, then feed
 * additional malformed and repeated notifications to the same decoder. */
#include <assert.h>
#include <string.h>
#include "pad_model.h"
enum { TOTAL = sizeof(script)/sizeof(script[0]), NOTIFICATIONS = 10 };
static unsigned begin, end;
static u8 frame[PAD_MAX];
static struct pad_event event;

static u64 input(const struct pad_io *io, u64 address, void *ev, struct pad_request *r, u64 *s) {
    assert(io == &endpoint && !address && !ev && s && r->count == 1);
    assert(r->ops[0].length == pad.maximum && r->ops[0].flags == 1);
    memcpy(r->ops[0].buffer,frame,pad.maximum);
    return 0;
}
static int sample(unsigned i, u64 ms) {
    assert(i < NOTIFICATIONS && !script[begin+i].out);
    memcpy(frame,script[begin+i].data,pad.maximum);
    return pad_read(&pad,ms,&event);
}
static void reset(void) {
    step = inject_error = short_read = skip = mismatch = 0;
    endpoint.queue = queue;
    assert(!pad.io);
}
static void open_pad(void) {
    reset();
    assert(pad_open(&pad,&endpoint,REGISTER));
    assert(pad.ready && !mismatch && pad.restore && !pad_open(&pad,&endpoint,REGISTER));
    begin = step;
    end = begin + NOTIFICATIONS;
    assert(end + (pad.layout.switches ? 4 : 2) == TOTAL);
}
static void close_pad(void) {
    endpoint.queue = queue;
    step = end;
    assert(pad_close(&pad) && !pad.io && !pad.ready && !pad.restore);
    assert(step == TOTAL && !mismatch);
}
static void descriptors(void) {
    struct pad_layout fields;
    const struct operation *r = script + 1;
    const u8 *raw = r->data+r->out;
    assert(pad_describe(&fields,raw,r->in));
    assert(!pad_describe(&fields,raw,r->in-1));
    assert(!pad_describe(&fields,raw,PAD_DESC+1));
    u8 copy[PAD_DESC];
    for (unsigned i=0;i<r->in;++i) {
        /* Some real descriptors end in unrelated vendor collections.
         * An earlier prefix may itself be a complete usable description. */
        pad_describe(&fields,raw,i);
        memcpy(copy,raw,r->in);
        copy[i] ^= 0xff;
        pad_describe(&fields,copy,r->in);
    }
    memcpy(copy,raw,r->in);
    for (unsigned i=1;i<r->in;++i)
        if (copy[i-1]==9 && copy[i]==0x52) copy[i] = 0x53;
    assert(!pad_describe(&fields,copy,r->in));
}

static void gestures(void) {
    open_pad();
    assert(batches[0]+batches[1]+batches[2]+batches[3] == NOTIFICATIONS);
    for (unsigned i=0;i<NOTIFICATIONS;++i) {
        int status = pad_read(&pad,i*10,&event);
        assert(!mismatch);
        if (i==1 || i==6) {
            assert(status==PAD_EVENT && event.dx<0 && !event.tap);
            assert(i==1 ? event.dy<0 : !event.dy);
        } else if (i==4) {
            assert(status==PAD_EVENT && event.tap && !event.dx && !event.dy);
        } else if (i>=8) {
            assert(status==PAD_EVENT && !event.tap && event.down==(i==8));
        } else assert(status==PAD_IDLE);
    }
    assert(step==end);
    close_pad();
}

static void cancellation(void) {
    open_pad();
    endpoint.queue = input;
    assert(sample(0,0)==PAD_IDLE);
    assert(sample(1,10)==PAD_EVENT);
    assert(sample(1,15)==PAD_IDLE && !event.dx && !event.dy);
    assert(sample(2,20)==PAD_IDLE && !event.tap && !event.dx && !event.dy);
    assert(sample(3,30)==PAD_IDLE && sample(4,211)==PAD_IDLE);
    assert(sample(8,230)==PAD_EVENT && event.down);
    --frame[0];
    assert(pad_read(&pad,240,&event)==PAD_CANCEL && !event.down);
    assert(sample(9,250)==PAD_IDLE && !event.tap);
    assert(sample(3,260)==PAD_IDLE);
    unsigned confidence=pad.layout.slot[0].confidence.bit;
    frame[2+confidence/8] ^= 1u << (confidence%8);
    assert(pad_read(&pad,262,&event)==PAD_CANCEL);
    assert(sample(4,265)==PAD_IDLE);
    assert(sample(3,270)==PAD_IDLE);
    unsigned id=pad.layout.slot[0].id.bit;
    frame[2+id/8] ^= 1u << (id%8);
    assert(pad_read(&pad,272,&event)==PAD_CANCEL);
    assert(sample(4,275)==PAD_IDLE);
    assert(sample(3,280)==PAD_IDLE);
    unsigned count=pad.layout.count.bit;
    frame[2+count/8] ^= 3u << (count%8);
    assert(pad_read(&pad,282,&event)==PAD_CANCEL);
    assert(sample(4,285)==PAD_IDLE);
    frame[0]=frame[1]=0;
    assert(pad_read(&pad,290,&event)==PAD_CANCEL && !pad.ready);
    close_pad();
}

/* Reply as an endpoint that Linux already left in precision mode.
 * Only the read transactions in the original script should occur. */
static u64 enabled(const struct pad_io *io, u64 index, void *ev, struct pad_request *r, u64 *s) {
    assert(r->count == 2);
    if (step == 2 || step == 5) step += 2;
    return queue(io,index,ev,r,s);
}
static void no_change(void) {
    reset();
    endpoint.queue = enabled;
    assert(pad_open(&pad,&endpoint,REGISTER));
    assert(!pad.restore && step==begin);
    assert(pad_close(&pad) && step==begin && !mismatch);
}

/* Valid transfer and length, but a different feature report ID.
 * Before a write we should just stop. After a write we owe a restore. */
static unsigned wrong_step;
static u64 wrong_id(const struct pad_io *io, u64 index, void *ev, struct pad_request *r, u64 *s) {
    u64 status=queue(io,index,ev,r,s);
    if (step==wrong_step) {
        assert(!status && r->count==2 && r->ops[1].length==4);
        r->ops[1].buffer[2]^=1;
        if (step==5 || step==6) step=TOTAL-2;
        else if (step==8) step=end;
    }
    return status;
}

static void wrong_feature(void) {
    const unsigned reads[]={3,5,6,8};
    for (unsigned i=0;i<(begin==8 ? 4u : 2u);++i) {
        reset();
        wrong_step=reads[i];
        endpoint.queue=wrong_id;
        assert(!pad_open(&pad,&endpoint,REGISTER) && !pad.io && !pad.restore);
        assert(!mismatch && step==(i ? TOTAL : 3));
    }
}

static void faults(void) {
    for (unsigned i=1;i<=3;++i) {
        reset();
        short_read = i;
        assert(!pad_open(&pad,&endpoint,REGISTER) && !pad.io && !mismatch && step==i);
    }
    reset();
    inject_error=5; /* Mode write succeeded but confirmation failed. */
    skip=TOTAL-2-5;
    assert(!pad_open(&pad,&endpoint,REGISTER) && !pad.io && !mismatch && step==TOTAL);
    if (begin==8) {
        reset();
        inject_error=8;
        skip=NOTIFICATIONS;
        assert(!pad_open(&pad,&endpoint,REGISTER) && !pad.io && !mismatch && step==TOTAL);
    }
    open_pad();
    inject_error=step+1;
    assert(pad_read(&pad,0,&event)==PAD_CANCEL && !pad.ready);
    step=end;
    inject_error=step+1;
    assert(!pad_close(&pad) && pad.restore && pad.io);
    assert(!pad_open(&pad,&endpoint,REGISTER));
    inject_error=0;
    close_pad();
}

int main(void) {
    descriptors();
    gestures();
    cancellation();
    no_change();
    wrong_feature();
    faults();
}
