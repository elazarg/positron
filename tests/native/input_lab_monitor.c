/* Exercise the recorder limit and the USB state machine without the firmware. */
#include <assert.h>
#include <string.h>
#include "observer.c"
#include "trace.c"

struct diagnostic diagnostic;
static const struct access provider = {.reply = &diagnostic};
const struct access *io = &provider;
u64 efi_main(void *image, struct system *s) {
    (void)image;
    (void)s;
    return 0;
}

static u8 face[9] = {9, 4, 0, 0, 2, 0xdc, 2, 1, 0};
static u8 endpoints[2][7] = {{7, 5, 2, 2, 0, 4, 0}, {7, 5, 0x81, 2, 0, 4, 0}};
static u8 reply[32];
static unsigned length;
static int remove_after_send, failed;
static u64 identify(struct usb *u, u8 *out) {
    assert(u);
    memcpy(out, face, sizeof(face));
    return 0;
}
static u64 descriptor(struct usb *u, u8 index, u8 *out) {
    assert(u && index < 2);
    memcpy(out, endpoints[index], 7);
    return 0;
}
static u64 transfer(struct usb *u, u8 address, void *out, u64 *n, u64 timeout, u32 *result) {
    assert(u == device && timeout > 0);
    if (address == 2) {
        assert(*n == FRAME && !memcmp(out, "PSIN01", 6));
        const u8 *frame = out;
        assert(get(frame + 102) == crc(frame, 102));
        if (remove_after_send) device = 0;
        if (failed) --*n;
    } else {
        assert(address == 0x81 && *n >= length);
        *n = length;
        if (!length) {
            *result = 0x40;
            return 0x8000000000000012ULL;
        }
        memcpy(out, reply, length);
    }
    return 0;
}
static void command(int key) {
    memcpy(reply, "PSIC01", 6);
    put(reply + 6, trace.stream.id);
    reply[10] = trace.stream.cue;
    reply[11] = key;
    put(reply + 12, crc(reply, 12));
    length = 16;
}

static void ports(void) {
    struct usb u = {.interface = identify, .endpoint = descriptor, .bulk = transfer};
    assert(serial(&u, &ep) && ep.in == 0x81 && ep.out == 2);
    for (int i = 3; i < 8; ++i) {
        face[i] ^= 1;
        assert(!serial(&u, &ep));
        face[i] ^= 1;
    }
    endpoints[1][2] = 1;
    assert(!serial(&u, &ep));
    endpoints[1][2] = 0x81;
    endpoints[0][5] = 2;
    assert(!serial(&u, &ep));
    endpoints[0][5] = 4;
    assert(serial(&u, &ep));
    struct stream *s = &trace.stream;
    device = &u;
    for (unsigned cue = 0; cue <= NO_CUE; ++cue) {
        s->cue = cue;
        for (unsigned i = 0; i < 256; ++i) {
            command(i);
            int allowed =
                i == 'r' || (i == '\r' && cue < TARGET) || (cue == NO_CUE && i >= '1' && i <= '4');
            assert(exchange(s) == (allowed ? (int)i : 0));
        }
    }
    command('r');
    ++s->id;
    assert(!exchange(s));
    command('r');
    reply[13] ^= 1;
    assert(!exchange(s));
    command('r');
    for (length = 0; length <= 32; ++length)
        if (length != 16) assert(!exchange(s));
    failed = 1;
    assert(exchange(s) == -1);
    failed = 0;
    remove_after_send = 1;
    assert(exchange(s) == -1 && !device);
    assert(exchange(s) == -1);
}

static void capacity(void) {
    struct survey f = {0};
    struct trial t = {0};
    struct packet p = {.bytes = MAX_PACKET};
    t.layout.count = MAX_FIELDS;
    diagnostic.step = "CONNECT CONTROLLER";
    diagnostic.ownership = "UNCLAIMED";
    trace_start(&f, TOUCH, 0);
    trace_access(&t, 1);
    for (unsigned i = 0; i <= TARGET; ++i) {
        for (unsigned j = 0; j < MAX_SAMPLES; ++j) trace_packet(&p);
        t.stage = i + 1;
        trace_decision(&t, 0);
    }
    assert(trace.stream.done == 1 && trace.stream.size < sizeof(trace.stream.data));
    trace.stream.done = 0;
    trace.stream.size = sizeof(trace.stream.data) - 1;
    trace_packet(&p);
    assert(trace.stream.done == 2 && trace.stream.size == sizeof(trace.stream.data));
    trace_start(&f, MENU, 0);
    assert(trace.stream.size == 20 && !trace.stream.done && !trace.last.bytes);
    const struct observer observer = {.encode = encode};
    u8 buffer[FRAME], grid[37][37];
    observer.encode(&trace.stream, 0, buffer);
    for (int i = 42; i < 102; ++i) assert(!buffer[i]);
    optical(buffer, grid);
    assert((grid[0][0] & 1) && !(grid[1][1] & 1));
    /* The panel asks for a byte offset, including on a short final page. */
    trace.stream.size = CHUNK + 1;
    trace.stream.data[CHUNK] = 0xa5;
    observer.encode(&trace.stream, CHUNK, buffer);
    assert(get(buffer + 14) == CHUNK && buffer[22] == 0xa5);
    for (int i = 23; i < 102; ++i) assert(!buffer[i]);
    assert(get(buffer + 102) == crc(buffer, 102));
}

int main(void) {
    capacity();
    ports();
    return 0;
}
