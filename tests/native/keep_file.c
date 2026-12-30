/* Exercise the exact file adapter with one fake selector and one named handle.
 * Neither the mock nor its caller has a token for any other filesystem. */
#include <assert.h>
#include <string.h>
#ifdef ACTIVE_NOTE
#include "../../bench/keep_file/active/storage.c"
#else
#include "../../bench/keep_file/file.c"
#endif

const unsigned char trial_id[16] = {12, 34};
static u8 drive[SIZE], sample[LENGTH], result[LENGTH], path[52], actual[52];
#ifdef ACTIVE_NOTE
static struct session choice;
#define token choice.source
#else
static struct ticket token;
#endif
static struct loaded app, parent;
static struct services bs;
static struct file root, handle;
static struct volume fs;
static u64 pos, mode;
static unsigned roots, opened, reads, writes, syncs, visits, root_open, file_open;
static int hardware, other;
static void *current;
enum failure {
    NONE,
    NO_ROOT,
    NO_NOTE,
    BAD_NAME,
    SHORT,
    NOT_ALLOCATED,
    DIRECTORY,
    LARGE,
    READ_ONLY,
    SHORT_INFO,
    READ_FAIL,
    SHORT_READ,
    SEEK_FAIL,
    WRITE_FAIL,
    SHORT_WRITE,
    SYNC_FAIL,
    CLOSE_FAIL,
    CHANGE_MARKER,
    CHANGE_BODY,
    CHANGE_TAIL
};
static enum failure fault;

static u64 lookup(void *object, const struct guid *id, void **out) {
    if (object == &app || object == &parent) {
        assert(id == &loaded_id);
        *out = object;
    } else {
        assert(object == current);
        if (id == &path_id)
            *out = actual;
        else {
            assert(id == &fs_id);
            *out = &fs;
        }
    }
    return 0;
}
static u64 open_volume(struct volume *v, struct file **out) {
    assert(v == &fs && !root_open && !file_open);
    ++roots;
    if (fault == NO_ROOT) return 1;
    *out = &root;
    root_open = 1;
    return 0;
}
static u64 open_file(struct file *f, struct file **out, const u16 *p, u64 flags, u64 attrs) {
    assert(f == &root && root_open && !file_open);
    assert(!memcmp(p, u"\\POSNOTE.BIN", sizeof(u"\\POSNOTE.BIN")));
    assert((flags == 1 || flags == 3) && !attrs);
    if (fault == NO_NOTE) return 1;
    mode = flags;
    *out = &handle;
    file_open = 1;
    ++opened;
    visits = 0;
    return 0;
}
static u64 close_file(struct file *f) {
    if (f == &root) {
        assert(root_open);
        root_open = 0;
        return 0;
    }
    assert(f == &handle && file_open && !root_open);
    file_open = 0;
    return fault == CLOSE_FAIL && mode == 3;
}
static u64 get_info(struct file *f, const struct guid *id, u64 *n, void *buffer) {
    assert(f == &handle && file_open && id == &info_id && *n >= sizeof(struct info));
    struct info *i = buffer;
    i->size = *n = 80 + sizeof(u"POSNOTE.BIN");
    i->length = SIZE - (fault == SHORT) + (fault == LARGE);
    i->allocated = SIZE - (fault == NOT_ALLOCATED);
    i->attributes = fault == READ_ONLY ? 1 : fault == DIRECTORY ? 16 : 32;
    memcpy(i->name, u"POSNOTE.BIN", sizeof(u"POSNOTE.BIN"));
    if (fault == BAD_NAME) i->name[0] = 'B';
    if (fault == SHORT_INFO) *n = 80;
    return 0;
}
static u64 seek(struct file *f, u64 at) {
    assert(f == &handle && file_open && at < SIZE);
    pos = at;
    return at && fault == SEEK_FAIL;
}
static u64 read_file(struct file *f, u64 *n, void *dst) {
    assert(f == &handle && file_open && !pos && *n == SIZE && !visits++);
    ++reads;
    if (fault == READ_FAIL) return 1;
    if (fault == SHORT_READ) --*n;
    if (fault == CHANGE_MARKER && mode == 3) drive[8] ^= 1;
    if (fault == CHANGE_BODY && mode == 3) drive[SECOND * SECTOR + 4] ^= 1;
    memcpy(dst, drive, *n);
    return 0;
}
static u64 write_file(struct file *f, u64 *n, const void *src) {
    assert(f == &handle && file_open && mode == 3 && visits == 1);
    u64 base = FIRST * SECTOR;
    assert((pos == base && *n == LENGTH - SECTOR) ||
           (pos == base + LENGTH - SECTOR && *n == SECTOR && syncs == 1));
    ++writes;
    if (fault == WRITE_FAIL) return 1;
    if (fault == SHORT_WRITE) --*n;
    memcpy(drive + pos, src, *n);
    return 0;
}
static u64 flush_file(struct file *f) {
    assert(f == &handle && file_open && mode == 3 && syncs + 1 == writes);
    ++syncs;
    if (fault == CHANGE_TAIL) drive[SIZE - 1] ^= 1;
    return fault == SYNC_FAIL;
}
static void turn(int before) {
    (void)before;
    assert(!root_open && !file_open);
}

#ifdef ACTIVE_NOTE
static u32 commits, reject, change, retries;
static u8 pending[32];
static void *retry(const u8 *digest) {
    assert(!file_open && !root_open && !live && !device && input_turn && !retries++);
    choice.retry = 0;
    return !memcmp(pending, digest, 32) ? current : 0;
}
static void *remount(void *old, const u8 *digest, void (*keyboard)(int)) {
    assert(keyboard == input_turn);
    assert(!root_open && !file_open && !device && !live && old == current);
    u8 hash[32];
    sha256(drive, sizeof(drive), hash);
    assert(!memcmp(digest, hash, 32));
    ++commits;
    current = current == &hardware ? &other : &hardware;
    if (reject == 2) {
        memcpy(pending, digest, 32);
        choice.retry = retry;
    }
    if (change) drive[SIZE - 1] ^= 1;
    return reject ? 0 : current;
}
#endif

static void setup(void) {
    current = &hardware;
    assert(!root_open && !file_open);
    roots = opened = reads = writes = syncs = 0;
    fault = NONE;
#ifdef LOCAL_NOTE
    token = (struct ticket){.magic = LOCAL_MAGIC, .slot = ~0u, .boot = NO_BOOT, .binding = {9}};
#else
    token =
        (struct ticket){.magic = TICKET_MAGIC, .kind = TRIAL_BOOT, .sequence = 3, .binding = {9}};
#endif
    memcpy(path, (u8[]){3, 5, 6, 0, 4, 0, 4, 1, 42, 0, 1, 0, 0, 0}, 14);
    store32(path + 14, 2048);
    store32(path + 22, 65536);
    store32(path + 30, 123);
    path[46] = path[47] = 1;
    store32(path + 48, 0x0004ff7f);
    assert(boot_partition(&token, path, sizeof(path)));
    memcpy(actual, path, sizeof(path));
    parent.device = &hardware;
    app = (struct loaded){
        .parent = &parent, .device = &hardware, .options_size = sizeof(token), .options = &token};
#ifdef ACTIVE_NOTE
    commits = reject = change = retries = retry_sync = 0;
    choice.commit = remount;
    choice.usb_first = 0;
    choice.retry = 0;
    app.options = &choice;
    app.options_size = sizeof(choice);
#endif
    bs.handle = lookup;
    fs.open = open_volume;
    root = (struct file){.open = open_file, .close = close_file};
    handle = (struct file){.info = get_info,
                           .read = read_file,
                           .write = write_file,
                           .seek = seek,
                           .close = close_file,
                           .flush = flush_file};
    memset(drive, 0, sizeof(drive));
    memcpy(drive, "POSNOTE1", 8);
    memcpy(drive + 8, trial_id, 16);
    memcpy(drive + 24, token.binding, 32);
    memcpy(drive + SIZE - SECTOR, drive, SECTOR);
    memcpy(drive + SIZE - SECTOR, "POSEND01", 8);
    input_turn = turn;
}

static void refuse(void) {
    bind_fixture(&app, &bs);
    assert(!live && !read_slot(FIRST, result) && !write_slot(FIRST, sample) && !writes);
    assert(!file_open && !root_open);
}

#ifdef ACTIVE_NOTE
static int usb_ready(void) { return !reject; }

static void exercise_handoff(void) {
    setup();
    app.options = &token;
    app.options_size = sizeof(token);
    refuse();
    setup();
    bind_fixture(&app, &bs);
    assert(!can_restart(&app));
    choice.usb_first = usb_ready;
    assert(can_restart(&app));
    reject = 1;
    assert(!can_restart(&app));
    reject = 0;
    assert(input_turn == turn && sync_file(&app) && device == &other);
    assert(can_restart(&app));
    input_turn = 0;
    assert(write_slot(FIRST, sample) && sync_file(&app));
    assert(device == &hardware && commits == 2 && !root_open && !file_open);
    for (int i = 0; i < 6; ++i) {
        setup();
        bind_fixture(&app, &bs);
        if (!i) app.options_size--;
        if (i == 1) choice.commit = 0;
        if (i == 2) token.magic = 0;
        if (i == 3) reject = 1;
        if (i == 4) change = 1;
        if (i == 5) fault = SHORT_READ;
        choice.usb_first = usb_ready;
        assert(can_restart(&app) == (i >= 4));
        assert(!sync_file(&app) && !live && commits == (i >= 3));
        unsigned calls = roots;
        assert(!sync_file(&app) && !write_slot(FIRST, sample) && !read_slot(FIRST, result));
        assert(roots == calls && !writes && !root_open && !file_open);
    }
    for (int i = 0; i < 9; ++i) {
        setup();
        bind_fixture(&app, &bs);
        reject = 2;
        if (i == 1) input_turn = 0; /* A terminal sync cannot be retried. */
        assert(!sync_file(&app) && commits == 1 && !device && !live && retry_sync == (i != 1));
        assert(!write_slot(FIRST, sample) && !read_slot(FIRST, result) && roots == 1);
        reject = 0;
        if (i == 2) choice.retry = 0;
        if (i == 3) input_turn = 0;
        if (i == 4) ++pending[0];
        if (i == 5) ++drive[SIZE - 1];
        if (i == 6) fault = SHORT_READ;
        if (i == 7) change = 1;
        if (i == 8) reject = 1;
        assert(sync_file(&app) == !i && !retry_sync && !writes && !syncs);
        assert(retries == (unsigned)(!i || i >= 4));
        assert(commits == 1 + (unsigned)(!i || i >= 7));
        assert(!root_open && !file_open);
        if (!i) {
            assert(live && device == &hardware && reads == 3 && mode == 1);
            assert(write_slot(FIRST, sample) && writes == 2 && syncs == 2);
        } else {
            unsigned calls = roots;
            assert(!live && !sync_file(&app) && !write_slot(FIRST, sample));
            assert(!read_slot(FIRST, result) && roots == calls && !writes);
        }
    }
}
#endif

int main(void) {
#ifdef LOCAL_NOTE
    setup();
    token.magic = TICKET_MAGIC;
    token.slot = 0;
    token.kind = TRIAL_BOOT;
    token.sequence = 3;
    refuse();
    assert(!roots);
    setup();
    token.running = drive;
    refuse();
    setup();
    token.work = drive;
    refuse();
    setup();
    token.boot = 1;
    refuse();
    setup();
    token.length = SIZE;
    refuse();
#endif
    setup();
    bind_fixture(&app, &bs);
    assert(live && roots == 1 && mode == 1 && !writes);
    for (unsigned s = 0; s < 256; s++) {
        if (s == FIRST || s == SECOND || s == REVISION) continue;
        assert(!read_slot(s, result) && !write_slot(s, sample));
    }
    assert(roots == 1 && !write_slot(~0U, sample));
    memset(sample, 0xac, LENGTH);
    assert(read_slot(FIRST, result) && empty(result, LENGTH));
    assert(write_slot(FIRST, sample) && writes == 2 && syncs == 2);
    assert(read_slot(FIRST, result) && !memcmp(result, sample, LENGTH));
    assert(read_slot(REVISION, result) && empty(result, LENGTH));
    assert(read_slot(SECOND, result) && empty(result, LENGTH));
    assert(opened == reads && !probe_available() && !begin_probe() && !end_probe(1));

    for (unsigned i = 0; i < 12; i++) {
        setup();
        switch (i) {
        case 0:
            app.parent = 0;
            break;
        case 1:
            parent.device = &other;
            break;
        case 2:
            --app.options_size;
            break;
        case 3:
            token.magic = 0;
            break;
        case 4:
            token.kind = KEEP_BOOT;
            break;
        case 5:
            token.slot = 1;
            break;
        case 6:
            ++token.sequence;
            break;
        case 7:
            ++token.disk;
            break;
        case 8:
            ++actual[4];
            break;
        case 9:
            --token.path_size;
            break;
        case 10:
            token.binding[0] = 0;
            break;
        case 11:
            actual[0] = 1;
            break;
        }
        refuse();
        assert(!roots);
    }
    unsigned offsets[] = {0, 8, 24, 56, SECTOR, FIRST * SECTOR - 1, SIZE - SECTOR, SIZE - 1};
    for (unsigned i = 0; i < sizeof(offsets) / sizeof(offsets[0]); i++) {
        setup();
        drive[offsets[i]] ^= 1;
        refuse();
    }
    for (int i = NO_ROOT; i <= SHORT_READ; i++) {
        setup();
        fault = i;
        refuse();
    }
    for (int i = NO_ROOT; i <= CHANGE_TAIL; i++) {
        setup();
        bind_fixture(&app, &bs);
        assert(live);
        fault = i;
        assert(!write_slot(FIRST, sample) && !live && writes <= 1);
        unsigned calls = roots;
        fault = NONE;
        assert(!write_slot(FIRST, sample) && !read_slot(FIRST, result) && roots == calls);
        assert(!file_open && !root_open);
    }
    setup();
    bind_fixture(&app, &bs);
    drive[REVISION * SECTOR] ^= 1;
    assert(!read_slot(SECOND, result) && !transport_ready());
#ifdef ACTIVE_NOTE
    exercise_handoff();
#endif
}
