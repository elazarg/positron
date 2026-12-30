/* One synthetic FAT32 USB on stdin. Enforce the firmware driver's boundary
 * and the exact Bulk-Only commands emitted on both sides of a sync. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#ifdef ACTIVE_NOTE
#include "../../bench/keep_file/active/remount.c"
#else
#include "../../bench/keep_file/power/owner.c"
#endif

static u8 disk[81920 * 512], path[70], actual[70];
static u32 update_at, note_at, root_at;
static int device, other, agent, fresh;
static u32 connects, interactive;
static struct loaded editor, child, parent;
static struct shutdown job;
static struct ticket token;
static struct entry entries[2];
static struct usb io;
static u32 claims, disconnects, frees, releases, syncs, transfers, reads, tags, stage, op, n, at;
static enum fault {
    OK,
    WRONG_TICKET,
    WRONG_PARENT,
    WRONG_PATH,
    OTHER_PARTITION,
    OTHER_USB,
    NOT_BLOCK,
    DIFFERENT_HANDLE,
    SHORT_PATH,
    WRONG_DEVICE,
    WRONG_ENDPOINT,
    TWO_DRIVERS,
    EXCLUSIVE,
    SHARED,
    WRONG_CONTROLLER,
    FREE_FAILED,
    DISCONNECT_FAILED,
    STILL_BLOCK,
    BLOCK_ERROR,
    CLAIM_FAILED,
    REPLACED,
    WRONG_SIZE,
    BAD_TAG,
    SHORT_IO,
    RESULT_ERROR,
    RESIDUE,
    CSW_ERROR,
    UNREADY,
    MBR,
    FAT_MISMATCH,
    BAD_MARKER,
    PENDING,
    WRONG_B,
    DUPLICATE,
    ROOT_ALIAS,
    UPDATE_ALIAS,
    BAD_LENGTH,
    WRONG_NOTE,
    SYNC_ERROR,
    CHANGED_AFTER,
    RELEASE_ERROR,
    OLD_MOUNT,
    LOST_DEVICE,
    CHANGED_MODEL,
    CONNECT_ERROR,
    NEW_USB,
    NO_BLOCK,
    SWITCH_DRIVER,
    BROKEN_ENDPOINT,
    NO_MOUNT,
    NEW_PATH,
    SHORT_MATCH
} fault;

#ifdef ACTIVE_NOTE
static u32 starts, ends;
static void input(int before) {
    assert(claims == 1 && !releases);
    if (before)
        assert(!stage && !error && starts++ == ends);
    else
        assert((!stage || error) && starts == ++ends);
}
#endif

static u64 lookup(void *h, const struct guid *id, void **out) {
    if (h == &editor || h == &child || h == &parent) {
        assert(id == &loaded_id && !disconnects);
        *out = h;
    } else if (h == &device) {
        assert(id == &path_id && !disconnects);
        *out = actual;
    } else if (h == &fresh) {
        assert(id == &path_id && connects == 1);
        *out = actual;
    } else {
        assert(h == &io);
        if (id == &block_id) {
            assert(disconnects == 1 && !claims);
            if (fault == BLOCK_ERROR) return 1;
            if (fault != STILL_BLOCK) return UNSUPPORTED;
        } else
            assert(id == &usb_id && (!disconnects || releases));
        *out = &io;
    }
    return 0;
}
static u64 locate_path(const struct guid *kind, u8 **p, void **out) {
#ifdef ACTIVE_NOTE
    if (kind == &fs_id) {
        assert(!memcmp(*p, path, 70));
        if (disconnects && !connects && fault != OLD_MOUNT) return 1;
        if (connects && fault == NO_MOUNT) return 1;
        *p += connects && fault == SHORT_MATCH ? 24 : 66;
        *out = connects ? &fresh : &device;
        return 0;
    }
    if (releases) {
        assert(syncs == 1 && !drive);
        if (fault == LOST_DEVICE || (connects && fault == NO_BLOCK && kind == &block_id)) return 1;
        if (connects && fault == NEW_USB) {
            *p += 24;
            *out = &other;
            return 0;
        }
    }
#endif
    assert((!disconnects || releases) && !memcmp(*p, path, 24) && path_end(*p + 24));
    assert(kind == &usb_id || kind == &block_id);
    *p += fault == SHORT_PATH ? 18 : 24;
    *out = (kind == &block_id && fault == DIFFERENT_HANDLE) ? (void *)&other : (void *)&io;
    return kind == &block_id && fault == NOT_BLOCK;
}
static u64 info(void *h, const struct guid *id, struct entry **list, u64 *count) {
    assert(h == &io && id == &usb_id && (!disconnects || connects));
    *list = entries;
    *count = 2;
    entries[0] = (struct entry){&agent, &io, 0x10, 1};
    entries[1] = (struct entry){&child, 0, 1, 1};
    if (connects && fault == SWITCH_DRIVER) entries[0].agent = &other;
    if (fault == TWO_DRIVERS) entries[1] = entries[0];
    if (fault == EXCLUSIVE) entries[1].attributes = 0x20;
    if (fault == SHARED) entries[0].count = 2;
    if (fault == WRONG_CONTROLLER) entries[0].controller = &other;
    return 0;
}
static u64 release_pool(void *p) {
    assert(p == entries && frees++ == connects);
    return fault == FREE_FAILED;
}
static u64 disconnect(void *handle, void *driver, void *specific) {
    assert(handle == &io && driver == &agent && !specific && frees == 1 && !disconnects++);
#ifndef ACTIVE_NOTE
    assert(job.detached);
    memset(&token, 0, sizeof(token)); /* The selector's data cannot be consulted again. */
#endif
    return fault == DISCONNECT_FAILED;
}
static u64 claim(void *h, const struct guid *id, void **obj, void *a, void *c, u32 mode) {
    assert(disconnects == 1 && h == &io && id == &usb_id && a == &child && c == h && mode == 0x10 &&
           !claims++);
    *obj = &io;
    return fault == CLAIM_FAILED;
}
static u64 release(void *h, const struct guid *id, void *a, void *c) {
    assert(claims == 1 && h == &io && id == &usb_id && a == &child && c == h && !releases++ &&
           !job.checked);
    return fault == RELEASE_ERROR;
}

#ifdef ACTIVE_NOTE
static u64 reconnect(void *h, void **drivers, void *rest, u8 recursive) {
    assert(h == &io && drivers && drivers[0] == &agent && !drivers[1] && !rest && recursive == 1);
    assert(!connects++ && releases == 1 && syncs == 1 && !drive && !stage && reads > 512);
    if (fault == NEW_PATH) actual[48] ^= 1;
    return fault == CONNECT_ERROR;
}
#endif

static u64 desc(struct usb *u, u8 *p) {
    assert(u == &io);
    memcpy(p, (u8[]){18, 1, 0, 0, 0, 0, 0, 0, 0xf4, 0x46, 1, 0}, 12);
    if (fault == WRONG_DEVICE || (claims && fault == REPLACED)) p[8] = 0;
    if (releases && fault == CHANGED_MODEL) p[8] = 0;
    return 0;
}
static u64 iface(struct usb *u, u8 *p) {
    assert(u == &io);
    memcpy(p, (u8[]){9, 4, 0, 0, 2, 8, 6, 0x50, 0}, 9);
    return 0;
}
static u64 ep(struct usb *u, u8 which, u8 *p) {
    assert(u == &io && which < 2);
    memcpy(p, (u8[]){7, 5, which ? 2 : 0x81, 2, 0, 4, 0}, 7);
    if (fault == WRONG_ENDPOINT || (connects && fault == BROKEN_ENDPOINT)) p[2] = 2;
    return 0;
}
static u64 send(struct usb *u, u8 endpoint, void *buf, u64 *size, u64 timeout, u32 *result) {
    u8 *p = buf;
    assert(u == &io && claims && !releases && timeout == (interactive ? 900 : 1500) && !*result);
    ++transfers;
    if (!stage) {
        assert(endpoint == 2 && *size == 31 && number(p) == 0x43425355 && number(p + 4) == ++tags);
        n = number(p + 8);
        op = p[15];
        at = __builtin_bswap32(number(p + 17)) * 512;
        assert(p[12] == (n ? 128 : 0) && !p[13] && p[14] == (op ? 10 : 6));
        assert(!p[16] && !p[21] && !p[22] && empty(p + 24, 7));
        if (op == 0x28) {
            assert(n && !(n % 512) && n <= 4096 && p[23] == n / 512 && at <= sizeof(disk) - n);
            ++reads;
        } else {
            assert(!at && !p[23] && (op == 0 || op == 0x25 || op == 0x35));
            assert(n == (op == 0x25 ? 8 : 0));
            if (op == 0x35) assert(!syncs++ && reads > 256);
        }
        stage = n ? 1 : 2;
        if (fault == SHORT_IO) --*size;
        if (fault == RESULT_ERROR) *result = 1;
    } else if (stage == 1) {
        assert(endpoint == 0x81 && *size == n && p == sector);
        if (op == 0x25) {
            store32(p, __builtin_bswap32(81919u));
            store32(p + 4, __builtin_bswap32(fault == WRONG_SIZE ? 4096u : 512u));
        } else {
            memcpy(p, disk + at, n);
            if (fault == MBR && !at) p[440] ^= 1;
            if ((fault == FAT_MISMATCH && at == (fat_start + fat_sectors) * 512) ||
                (fault == BAD_MARKER && at == update_at + FILE_BYTES - 512) ||
                (fault == PENDING && at == update_at + 512) ||
                (fault == WRONG_B && at == update_at + 1024) ||
                (fault == CHANGED_AFTER && syncs && at == note_at))
                p[0] ^= 1;
            if (at == root_at) {
                if (fault == DUPLICATE) memcpy(p + 128, p + 96, 32);
                if (fault == BAD_LENGTH) p[96 + 28] ^= 1;
                if (fault == ROOT_ALIAS) put(p + 96 + 26, 2);
                if (fault == UPDATE_ALIAS) put(p + 96 + 26, word(p + 64 + 26));
            }
        }
        stage = 2;
    } else {
        assert(endpoint == 0x81 && *size == 13);
        store32(p, 0x53425355);
        store32(p + 4, tags + (fault == BAD_TAG));
        store32(p + 8, fault == RESIDUE);
        p[12] = fault == CSW_ERROR ? 2 : fault == UNREADY || (fault == SYNC_ERROR && op == 0x35);
        stage = 0;
    }
    return 0;
}

#ifndef ACTIVE_NOTE
static void reset(u32 type, u64 status, u64 size, const void *data) {
    (void)type;
    (void)status;
    (void)size;
    (void)data;
    assert(0 && "The child cannot request power off");
}

#endif

static void run(enum fault f) {
    connects = 0;
    fault = f;
    claims = disconnects = frees = releases = syncs = transfers = reads = tags = stage = serial =
        error = capacity = 0;
    struct services bs = {.handle = lookup,
                          .path = locate_path,
                          .pool = {0, release_pool},
                          .maintenance = {info},
                          .disconnect = disconnect,
                          .open = claim,
                          .release = release};
#ifdef ACTIVE_NOTE
    bs.connect = reconnect;
#else
    struct reset_table rt = {.header = {.signature = 0x56524553544e5552ULL, .size = sizeof(rt)},
                             .reset = reset};
    struct system sys = {.bs = &bs, .runtime = &rt};
#endif
    job = (struct shutdown){.magic = OFF_MAGIC};
    sha256(disk + note_at, NOTE_SIZE, job.digest);
    if (f == WRONG_NOTE) job.digest[15] ^= 1;
#ifdef LOCAL_NOTE
    token = (struct ticket){.magic = LOCAL_MAGIC, .slot = ~0u, .boot = NO_BOOT};
#else
    token = (struct ticket){.magic = TICKET_MAGIC, .kind = TRIAL_BOOT, .sequence = 3};
#endif
    sha256(disk + update_at, 512, token.binding);
    memcpy(actual, path, sizeof(path));
    if (f == OTHER_PARTITION) actual[48] ^= 1;
    if (f == OTHER_USB) actual[22] ^= 1;
    assert(boot_partition(&token, actual, sizeof(actual)));
    if (f == WRONG_TICKET) {
#ifdef LOCAL_NOTE
        token.magic = TICKET_MAGIC;
        token.slot = 0;
        token.kind = TRIAL_BOOT;
        token.sequence = 3;
#else
        token.kind = KEEP_BOOT;
#endif
    }
    if (f == WRONG_PATH) {
        actual[17] ^= 1;
        token.path = path;
    }
    parent.device = f == WRONG_PARENT ? &other : &device;
    editor = (struct loaded){
        .device = &device, .parent = &parent, .options = &token, .options_size = sizeof(token)};
    child = (struct loaded){.parent = &editor, .options = &job, .options_size = sizeof(job)};
    io = (struct usb){.descriptor = desc, .interface = iface, .endpoint = ep, .bulk = send};
#ifdef ACTIVE_NOTE
    token.path = path;
    starts = ends = 0;
    void *result = remount(&bs, &child, parent.device, &token, job.digest, interactive ? input : 0);
    assert(!transfer_turn && !drive && starts == ends && starts == (interactive ? tags : 0));
    assert(result == (f == OK ? &fresh : 0));
    assert(connects == (f == OK || f >= CONNECT_ERROR));
    assert(disconnects == (f == OK || f >= DISCONNECT_FAILED));
    if (f == OK) assert(frees == 2 && drive == 0);
#else
    u64 rc = sync_main(&child, &sys);
    if (rc != (f == OK ? 0 : UNSUPPORTED))
        fprintf(stderr, "fail %d rc %llx, %u disconnects, %u tags, %u reads, %u syncs, err %u\n", f,
                rc, disconnects, tags, reads, syncs, error);
    assert(rc == (f == OK ? 0 : UNSUPPORTED));
    assert(job.checked == (f == OK));
    assert(disconnects == (f == OK || f >= DISCONNECT_FAILED) && job.detached == disconnects);
#endif
    assert(claims == (f == OK || f >= CLAIM_FAILED));
    assert(releases == (f == OK || f > CLAIM_FAILED));
    assert(syncs == (f == OK || f >= SYNC_ERROR));
    if (!releases || f == REPLACED) assert(!transfers);
    if (f == UNREADY) assert(tags == 4);
    if (f == OK) assert(reads > 512 && !stage);
    if (f == SHORT_IO || f == RESULT_ERROR) assert(transfers == 1);
}

int main(void) {
    assert(fread(disk, 1, sizeof(disk), stdin) == sizeof(disk));
    root_at = (2048 + word(disk + 2048 * 512 + 14) + 2 * number(disk + 2048 * 512 + 36)) * 512;
    update_at = root_at + (word(disk + root_at + 64 + 26) - 2) * 512;
    note_at = update_at + FILE_BYTES;
    memcpy(path, (u8[]){2, 1, 12, 0, 0xd0, 0x41, 3, 10, 0, 0, 0, 0,  1, 1, 6,
                        0, 0, 20, 3, 5,    6,    0, 0,  0, 4, 1, 42, 0, 1},
           29);
    store32(path + 32, 2048);
    store32(path + 40, 77824);
    store32(path + 48, 0x042feb41);
    path[64] = path[65] = 1;
    store32(path + 66, 0x0004ff7f);
#ifdef ACTIVE_NOTE
    run(OK); /* The terminal power path has no keyboard callback. */
    interactive = 1;
    enum fault last = SHORT_MATCH;
#else
    enum fault last = RELEASE_ERROR;
#endif
    for (enum fault f = OK; f <= last; f++)
        run(f);
    unsigned calls = transfers;
    error = 0;
    assert(!command(0x2a, 3, 512) && !command(0x35, 0, 0));
    error = 0;
    assert(!command(0x28, capacity - 1, 1024));
    error = 0;
    assert(!command(0x28, 0, 513));
    error = 0;
    assert(!command(0x35, 1, 0));
    assert(calls == transfers);
    return 0;
}
