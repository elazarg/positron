/* A synthetic USB IO protocol. Record every command and status stage. */
#include <assert.h>
#include <string.h>
#include "../../bench/keep_media/device.c"

const unsigned direct_usb = 1;
const u8 trial_id[16] = {42};

enum test {
    OK,
    BUSY,
    HEADER,
    CHANGED,
    SHORT,
    RESIDUE,
    COMMAND_FAILED,
    OVERFLOW,
    TAG,
    PHASE,
    FAIL_SYNC,
    FAIL_CLOSE
};
static enum test mode;
static unsigned calls, writes, syncs, releases;
static u32 tag, bytes, position;
static u8 opcode;
static struct usb io;
static struct services bs;
static u8 payload[SECTOR * SECTORS];
static unsigned turns;

static void turn(int before) {
    assert(before == !(turns & 1));
    ++turns;
}

static u64 transfer(struct usb *device, u8 pipe, void *data, u64 *n, u64 timeout, u32 *status) {
    assert(device == &io && claimed == device && timeout == (input_turn ? 900 : 1500));
    assert(!input_turn || (turns & 1));
    u8 *p = data;
    ++calls;
    *status = 0;
    if (*n == 31) {
        assert(pipe == outgoing && little(p) == 0x43425355 && p[14] == 10);
        tag = little(p + 4);
        bytes = little(p + 8);
        opcode = p[15];
        position = __builtin_bswap32(little(p + 17));
        assert(bytes == p[23] * SECTOR && !p[22] && !p[13]);
        if (opcode == 0x28) {
            assert(p[12] == 128);
            assert((!position && bytes == SECTOR) ||
                   (region(position) && bytes == sizeof(payload)));
        } else if (opcode == 0x2a) {
            assert(!p[12]);
            assert((region(position) && bytes == sizeof(payload) - SECTOR) ||
                   (region(position - SECTORS + 1) && bytes == SECTOR));
            ++writes;
        } else {
            assert(opcode == 0x35 && !position && !bytes && !p[12]);
            ++syncs;
        }
    } else if (*n == 13) {
        assert(pipe == incoming);
        put(p, 0x53425355);
        put(p + 4, tag + (mode == TAG));
        put(p + 8, mode == OVERFLOW                              ? bytes + 1
                   : (mode == COMMAND_FAILED || mode == RESIDUE) ? bytes
                                                                 : 0);
        p[12] = mode == PHASE ? 2
                              : mode == COMMAND_FAILED || mode == OVERFLOW ||
                                    (mode == FAIL_SYNC && opcode == 0x35);
    } else {
        assert(*n == bytes);
        if (opcode == 0x28) {
            assert(pipe == incoming);
            memset(data, 0, *n);
            if (!position) {
                memcpy(p, "USBNOTE1", 8);
                memcpy(p + 8, trial_id, 16);
                if (mode == HEADER || (mode == CHANGED && writes)) p[8] ^= 1;
            }
        } else
            assert(pipe == outgoing);
        if (mode == SHORT) --*n;
    }
    return 0;
}

static u64 open_io(void *dev, const struct guid *id, void **out, void *owner, void *controller,
                   u32 flags) {
    assert(dev == selected && id == &usb_id && controller == dev && owner == driver.handle);
    assert(flags == 0x10);
    *out = &io;
    return mode == BUSY ? UNSUPPORTED : 0;
}
static u64 release_io(void *dev, const struct guid *id, void *owner, void *controller) {
    assert(dev == selected && id == &usb_id && controller == dev && owner == driver.handle);
    assert(!live);
    ++releases;
    return mode == FAIL_CLOSE ? UNSUPPORTED : 0;
}
static u64 descriptor(struct usb *device, u8 *face) {
    assert(device == &io);
    memcpy(face, (u8[]){9, 4, 0, 0, 2, 8, 6, 0x50, 0}, 9);
    return 0;
}
static u64 endpoint(struct usb *device, u8 i, u8 *e) {
    assert(device == &io && i < 2);
    memcpy(e, (u8[]){7, 5, i ? 0x81 : 2, 2, 0, 4, 0}, 7);
    return 0;
}
static void reset(enum test which) {
    mode = which;
    calls = writes = syncs = releases = 0;
    inspecting = ended = 0;
    claimed = 0;
    enabled = 1;
    live = !start(&driver, selected, 0);
    enabled = 0;
    assert(live == (mode != BUSY));
}

int main(void) {
    services = &bs;
    bs.open = open_io;
    bs.release = release_io;
    driver.handle = &driver;
    selected = &io;
    io.interface = descriptor;
    io.endpoint = endpoint;
    io.bulk = transfer;
    reset(BUSY);
    assert(!write_slot(FIRST, payload) && !calls);
    assert(!finish_usb() && !calls && !releases);

    reset(FAIL_SYNC);
    assert(!finish_usb() && syncs == 1 && !releases && transport_ready());
    mode = OK;
    assert(finish_usb() && syncs == 2 && releases == 1 && !writes && !claimed);
    assert(!probe_available() && !begin_probe());
    unsigned closed = calls;
    assert(!read_slot(FIRST, payload) && !finish_usb() && calls == closed);
    reset(FAIL_CLOSE);
    assert(!finish_usb() && !transport_ready() && syncs == 1 && releases == 1 && claimed);
    closed = calls;
    assert(!finish_usb() && !write_slot(FIRST, payload) && calls == closed);
    assert(!begin_probe());
    reset(HEADER);
    assert(!finish_usb() && !syncs && !writes && releases == 1);

    reset(OK);
    inspecting = 1;
    assert(!transport_ready() && !write_slot(FIRST, payload) && !finish_usb() && !calls);
    assert(read_slot(SECOND, payload) && !writes && !syncs);
    assert(!end_probe(0) && releases == 1 && !transport_ready() && !claimed);
    assert(!end_probe(1));
    reset(OK);
    inspecting = 1;
    assert(read_slot(FIRST, payload) && end_probe(1) && transport_ready());
    assert(write_slot(SECOND, payload) && writes == 2 && syncs == 3);

    reset(OK);
    assert(!write_slot(0, payload) && !write_slot(SECOND + 1, payload) && !calls);
    assert(write_slot(REVISION, payload) && syncs == 3 && writes == 2);
    assert(read_slot(FIRST, payload));
    assert(!stop(&driver, selected, 0, 0));
    assert(!transport_ready() && !write_slot(FIRST, payload));

    reset(HEADER);
    assert(!write_slot(FIRST, payload) && !writes && !syncs && !claimed);
    reset(CHANGED);
    assert(!write_slot(FIRST, payload) && writes == 1 && syncs == 2 && !claimed);
    reset(FAIL_SYNC);
    assert(!write_slot(SECOND, payload) && !writes && syncs == 1);

    reset(COMMAND_FAILED);
    input_turn = turn;
    assert(!read_slot(SECOND, payload) && transport_ready());
    assert(turns == 2);
    mode = OK;
    assert(read_slot(SECOND, payload));
    assert(turns == 6);
    enum test corrupt[] = {SHORT, RESIDUE, OVERFLOW, TAG, PHASE};
    for (unsigned i = 0; i < sizeof(corrupt) / sizeof(*corrupt); ++i) {
        reset(corrupt[i]);
        turns = 0;
        assert(!read_slot(SECOND, payload) && !transport_ready());
        unsigned stopped = calls;
        mode = OK;
        assert(!read_slot(SECOND, payload) && !write_slot(REVISION, payload) && stopped == calls);
        assert(!begin_probe() && calls == stopped);
        assert(turns == 2);
    }
}
