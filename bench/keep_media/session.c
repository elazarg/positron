/* Scratchpad only. The pinned pointer driver can request a local count.
 * Storage and power actions require the keyboard. */
#include "journal.h"
#include "driver.h"
#include "worker/worker.h"
#include "view.h"
#include "finish.h"

void bind_fixture(void *, struct services *);
static struct desktop desk = {.view = NOTE};
static struct workspace book;
static struct request mouse = {.operation = MOUSE};
static struct cursor pointer;
static struct system *host;
static void *deadline;
static int shown;
static const char *worker;
static const struct guid graphics_id = {
    0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};

static const char *revision(void) {
    if (book.sequence && !transport_ready()) return "Storage stopped    /    Edits in RAM";
    if (store_stale) return "Last storage check failed    /    F10  Try again";
    switch (book.result) {
    case NO_STORE:
        return book.boot ? "Trial USB unavailable    /    RAM only"
                         : "Boot identity unavailable    /    RAM only";
    case BAD_LOG:
        return "Journal unreadable or inconsistent    /    No writes";
    case EMPTY:
        return book.request.state == SELECTED ? "Trial USB selected" : "RAM only";
    case ISSUE_FAILED:
        return book.checking ? "Revision withheld" : "Checkpoint failed    /    Revision withheld";
    case WITHHELD:
        return "Revision withheld    /    F3  Keep confirmed text";
    case UNREADABLE:
        return transport_ready() ? "Revision unreadable    /    F5  Check again"
                                 : "USB stopped    /    Restart to check revision";
    case MISSING:
        return "Revision missing    /    F5  Check again";
    case PARTIAL:
        return "Revision partial or damaged    /    F5  Check again";
    case CONFLICT:
        return "Revision conflict    /    No repeat write";
    case MATCH: {
        if (book.issue_error)
            return "Revision read back after an I/O error    /    Restart to check";
        int same = same_revision(&book.request.snapshot, desk.draft.text, desk.draft.size);
        if (book.origin)
            return same ? "Current revision verified on restart"
                        : "Earlier revision verified on restart";
        return same ? "Current revision read back" : "Earlier revision read back";
    }
    }
    return "";
}

static const char *checkpoint(void) {
    if (book.result == EMPTY && book.request.state == SELECTED && !desk.draft.size)
        return "Type a note first    /    F2  Cancel";
    if (book.result == EMPTY)
        return book.request.state == SELECTED
                   ? "F3  Keep revision and checkpoint draft    /    F2  Cancel"
                   : "F2  Select trial USB";
    if ((book.sequence || book.checking) && !transport_ready()) {
        if (!can_reconnect(&book)) return "Keep this session open to continue editing";
        if (book.attachment == PROBE_FAILED)
            return "USB check failed    /    F5  Check original USB again";
        return book.checking || book.save_failed
                   ? "Checkpoint unverified    /    F5  Check reconnected USB"
                   : "F5  Check reconnected USB";
    }
    if (book.checking) return "Checkpoint unverified    /    F5  Check again";
    if (!book.sequence) return "Local editing available";
    if (book.save_failed) return "Checkpoint unverified    /    Current edits in RAM";
    if (book.attachment == REATTACHED)
        return book.dirty ? "USB checked    /    F4  Checkpoint draft and cursor"
                          : "USB checked    /    Current checkpoint read back";
    if (book.dirty) return "Changes in RAM    /    F4  Checkpoint draft and cursor";
    if (book.fallback) return "Recovered checkpoint    /    Other slot missing or damaged";
    return book.recovered ? "Recovered checkpoint"
                          : "Checkpoint read back    /    Restart to check persistence";
}

/* A per-boot label for evidence only. Media access requires its own identity. */
static u64 boot_label(void) {
    u32 leaf = 1, features;
    __asm__ volatile("cpuid" : "+a"(leaf), "=c"(features) : : "ebx", "edx");
    if (!(features & (1u << 30))) return 0;
    for (unsigned i = 0; i < 16; ++i) {
        u64 n;
        u8 ready;
        __asm__ volatile("rdrand %0; setc %1" : "=r"(n), "=qm"(ready) : : "cc");
        if (ready && n) return n;
    }
    return 0;
}

static void stamp(unsigned x, unsigned y, const char *name, u64 id) {
    char chars[17];
    for (unsigned i = 0; i < 16; ++i)
        chars[15 - i] = "0123456789ABCDEF"[(id >> (4 * i)) & 15];
    chars[16] = 0;
    label(x, y, SOFT, name);
    label(x + 32, y, SOFT, chars);
}

static void paint(int fresh, int waiting) {
    notebook(&desk.draft);
    label(360, 16, SOFT, "CHECKPOINT");
    decimal(&sheet, 426, 16, book.sequence);
    stamp(W - 146, 16, "BOOT", book.boot);
    if (book.origin) stamp(W - 146, 57, "FROM", book.origin);
    if (book.request.snapshot.size) {
        const struct note *n = &book.request.snapshot;
        char excerpt[29];
        unsigned i = 0;
        for (; i < n->size && i < 25 && n->text[i] != '\n'; ++i)
            excerpt[i] = n->text[i];
        if (i < n->size)
            for (unsigned j = 0; j < 3; ++j)
                excerpt[i++] = '.';
        excerpt[i] = 0;
        label(164, 57, SOFT, "CONFIRMED");
        label(232, 57, WHITE, excerpt);
    }
    label(16, H - 47, CYAN,
          waiting && book.result == ISSUE_FAILED ? "Confirmed text pending" : revision());
    const char *prompt = waiting ? "Waiting for USB storage" : end_status();
    label(16, H - 32, WHITE, prompt ? prompt : checkpoint());
    if (waiting && direct_usb) label(W - 130, H - 32, CYAN, "Edit and count only");
    label(16, H - 17, WHITE, worker);
    if (!waiting && !in_menu(ending) && power_available())
        label(W - 112, H - 17, CYAN, "F10  End session");
    if (!in_menu(ending) && pointer.shown) {
        rect(16, H - 8, 90, 1, CYAN);
        arrow(&pointer);
    }
    shown = present(fresh || !shown);
}

/* This entry point can run between storage commands. It must not dispatch
 * another transfer, change the confirmed text or enter the power menu. */
static void local_key(struct key k) {
    static const unsigned keys[] = {0, UP, DOWN, RIGHT, LEFT, HOME, END, 0, DEL};
    struct note *n = &desk.draft;
    unsigned size = n->size, cursor = n->cursor;
    if (k.scan) {
        if (k.scan < sizeof(keys) / sizeof(keys[0]))
            action(&desk, keys[k.scan]);
        else if (k.scan != 16)
            return;
    } else if (k.code == '\r')
        action(&desk, '\n');
    else if (k.code == '\t' || k.code == '\b' || (k.code >= ' ' && k.code <= '~'))
        action(&desk, k.code);
    if (size != n->size || cursor != n->cursor) book.dirty = 1;
    worker = worker_step(n, k.scan, size != n->size);
}

static int clamp(int n, int limit) { return n < 0 ? 0 : n > limit ? limit : n; }

static int motion(void) {
    struct relative r;
    int status = mouse.mouse.report(&r);
    if (!status) return 0;
    struct cursor *c = &pointer;
    if (status != 1 || in_menu(ending)) {
        c->down = c->shown = c->pressed = 0;
        return 1;
    }
    c->x = clamp(c->x + r.x, W - 7);
    c->y = clamp(c->y + r.y, H - 13);
    c->shown = 1;
    int count = shown && c->x >= 16 && c->x < 106 && c->y >= (int)H - 22 && c->y < (int)H - 6;
    if (r.left && !c->down) c->pressed = count;
    if (!r.left && c->down && c->pressed && count) worker = worker_step(&desk.draft, 16, 0);
    c->down = r.left;
    return 1;
}

/* Drain ready keys only between complete commands. After a command takes
 * 50 ms, give the firmware up to 150 ms to deliver queued reports. The
 * timer comes first in WaitForEvent. Even a stuck key has a finite turn. */
static void serve_input(int before) {
    struct services *bs = host->bs;
    u64 (*check)(void *) = bs->check;
    if (before) {
        if (deadline && bs->set_timer(deadline, 2, 500000)) deadline = 0;
        return;
    }
    int slow = deadline && !check(deadline) && !bs->set_timer(deadline, 2, 1500000);
    void *events[] = {deadline, host->in->wait};
    for (unsigned i = 0; i < 32; ++i) {
        struct key k;
        u64 which;
        if (slow && (bs->wait(2, events, &which) || !which)) break;
        if (host->in->read(host->in, &k)) break;
        local_key(k);
        paint(0, 1);
    }
}

static void keypress(struct key k) {
    pointer.pressed = 0;
    if (!ready_screen()) shown = 0;
    if (end_key(k, shown, &book, &desk.draft)) return;
    if (k.scan < 12 || k.scan > 15) {
        local_key(k);
        return;
    }
    /* A failed Blt requires a full repaint before another storage action. */
    int reconnecting = k.scan == 15 && !transport_ready() && can_reconnect(&book);
    if (shown && k.scan != 12 && (transport_ready() || reconnecting)) paint(0, 1);
    if (!shown) return;
    input_turn = serve_input;
    media_key(&book, &desk.draft, k.scan);
    input_turn = 0;
    if (reconnecting && transport_ready()) store_stale = 0;
}

u64 media_main(void *image, struct system *sys) {
    if (!image || !sys || !sys->bs || !sys->in || !sys->in->read || !sys->in->wait ||
        sys->header.signature != 0x5453595320494249ULL || sys->header.size < sizeof(*sys) ||
        sys->bs->header.signature != 0x56524553544f4f42ULL ||
        sys->bs->header.size < sizeof(*sys->bs))
        return UNSUPPORTED;
    struct services *bs = sys->bs;
    output = interface(bs, 0, &graphics_id);
    if (!bs->wait || !bs->watchdog || bs->watchdog(0, 0x10000, 0, 0) || !ready_screen())
        return UNSUPPORTED;
    runtime = sys->runtime;
    host = sys;
    if (direct_usb && bs->event && bs->check && bs->set_timer &&
        bs->event(0x80000000, 0, 0, 0, &deadline))
        deadline = 0;
    book.boot = boot_label();
    if (book.boot) bind_fixture(image, bs);
    open_store(&book, &desk.draft);
    void *events[] = {sys->in->wait, 0};
    unsigned count = 1;
    if (bs->event && bs->set_timer && run_driver(bs, image, &mouse) == PRESENT &&
        mouse.mouse.stop && mouse.mouse.bind && mouse.mouse.report) {
        stop_pointer = mouse.mouse.stop;
        if (mouse.mouse.bind() == 1 && !bs->event(0x80000000, 0, 0, 0, &events[1]) &&
            events[1] && !bs->set_timer(events[1], 1, 160000))
            count = 2;
    }
    worker = worker_step(&desk.draft, 0, 1);
    paint(1, 0);
    for (;;) {
        u64 index;
        struct key k;
        if (bs->wait(count, events, &index) && bs->stall) bs->stall(16000);
        if (!sys->in->read(sys->in, &k)) {
            keypress(k);
            paint(0, 0);
        } else if (count == 2 && motion())
            paint(0, 0);
    }
}
