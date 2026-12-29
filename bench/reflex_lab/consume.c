/* Keep the earlier opening/closing fixture. Feed the driver only bytes
 * forwarded by the second hart, with the adapter's padding restored. */
#include <stdio.h>
#include <string.h>
#include "pad_model.h"

static u64 receive(const struct pad_io *io, u64 address, void *event,
                   struct pad_request *r, u64 *status) {
    if (io != &endpoint || address || event || !status || r->count != 1 ||
        r->ops[0].flags != 1 || r->ops[0].length != pad.maximum) return 1;
    u8 *frame = r->ops[0].buffer;
    memset(frame, 0xa5, pad.maximum);
    unsigned n = pad.layout.bytes + 2;
    return fread(frame, 1, n, stdin) != n;
}

int main(void) {
    if (!pad_open(&pad, &endpoint, REGISTER)) return 1;
    endpoint.queue = receive;
    unsigned count = 0;
    for (unsigned i = 0; i < sizeof(batches)/sizeof(*batches); ++i) count += batches[i];
    for (unsigned i = 0; i < count; ++i) {
        struct pad_event e;
        int result = pad_read(&pad, 10 * i, &e);
        if (result == PAD_CANCEL) return 1;
        printf("%d %d %d %d\n", e.dx, e.dy, e.down, e.tap);
        if (fflush(stdout)) return 1;
    }
    /* One additional, correctly framed multi-contact packet. */
    struct pad_event extra;
    if (pad_read(&pad, 10 * count, &extra) != PAD_CANCEL) return 1;
    endpoint.queue = queue;
    step += count;
    if (!pad_close(&pad) || mismatch || step != sizeof(script)/sizeof(*script)) return 1;
    return getchar() != EOF;
}
