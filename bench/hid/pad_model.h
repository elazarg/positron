/* An ordered bus transcript generated independently from the parsed driver
 * layout. Reject an extra operation, a split transaction or a wrong byte. */
#include "../../gate/x86/i2c_pad/pad.h"
#include "packets.h"

static unsigned step, mismatch, inject_error, short_read, skip;
static u64 queue(const struct pad_io *io, u64 address, void *event,
                 struct pad_request *r, u64 *status) {
    (void)io;
    unsigned index = step++;
    if (index >= sizeof(script)/sizeof(script[0]) || address || event || !status) goto bad;
    const struct operation *op = script + index;
    if (r->count != (unsigned)!!op->out + !!op->in) goto bad;
    if (op->out) {
        struct pad_op *tx = r->ops;
        if (tx->flags || tx->length != op->out) goto bad;
        for (unsigned i = 0; i < op->out; ++i)
            if (tx->buffer[i] != op->data[i]) goto bad;
    }
    if (op->in) {
        struct pad_op *rx = r->ops + !!op->out;
        if (rx->flags != 1 || rx->length != op->in) goto bad;
        for (unsigned i = 0; i < op->in; ++i) rx->buffer[i] = op->data[op->out+i];
        if (short_read == step) --rx->length;
    }
    if (inject_error == step) { *status = 1; step += skip; }
    return 0;
bad:
    mismatch = 1;
    return 1;
}
static struct pad_io endpoint = {queue};
static struct pad_state pad;
