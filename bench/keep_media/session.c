/* Scratchpad only. Reuse the real editor, presenter, owner and local worker.
 * No radio, firmware console fallback, optional drivers or device discovery. */
#include "journal.h"
#include "worker/worker.h"
#include "graphics.c"
#include "finish.h"

void bind_fixture(void *, struct services *);
static struct desktop desk = {.view = NOTE};
static struct workspace book;
static struct display output;
static int shown;
static const char *worker;
static const struct guid graphics_id = {
    0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};

static const char *revision(void) {
    if (book.sequence && !transport_ready()) return "USB stopped    /    Edits in RAM";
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
    if (book.checking)
        return transport_ready() ? "Checkpoint unverified    /    F5  Check again"
                                 : "USB stopped    /    Current edits in RAM";
    if (!book.sequence) return "Local editing available";
    if (book.save_failed) return "Checkpoint unverified    /    Current edits in RAM";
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

static void paint(int fresh) {
    struct layout l = geometry(&output);
    header(&desk, l);
    notebook(&desk, l);
    rect(l.w - 180, 12, 180, 16, BG);
    stamp(l.w - 146, 16, "BOOT", book.boot);
    rect(l.w - 104, 47, 88, 24, BG);
    if (book.origin) stamp(l.w - 146, 57, "FROM", book.origin);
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
    rect(0, l.h - 54, l.w, 54, BG);
    label(16, l.h - 47, CYAN, revision());
    const char *prompt = end_status();
    label(16, l.h - 32, WHITE, prompt ? prompt : checkpoint());
    label(16, l.h - 17, WHITE, worker);
    if (!in_menu(ending) && power_available())
        label(l.w - 112, l.h - 17, CYAN, "F10  End session");
    shown = present(&output, fresh || !shown);
}

static void keypress(struct key k) {
    static const unsigned keys[] = {0, UP, DOWN, RIGHT, LEFT, HOME, END, 0, DEL};
    struct note *n = &desk.draft;
    if (end_key(k, shown, &book, n)) return;
    unsigned size = n->size, cursor = n->cursor;
    if (k.scan && k.scan < sizeof(keys) / sizeof(keys[0]))
        action(&desk, keys[k.scan]);
    else if (k.scan) {
        /* A failed presentation needs a complete repaint before another
         * selection, confirmation or checkpoint key can take effect. */
        if (shown) media_key(&book, n, k.scan);
    } else if (k.code == '\r')
        action(&desk, '\n');
    else if (k.code == '\t' || k.code == '\b' || (k.code >= ' ' && k.code <= '~'))
        action(&desk, k.code);
    if (size != n->size || cursor != n->cursor) book.dirty = 1;
    worker = worker_step(n, k.scan, size != n->size);
}

u64 media_main(void *image, struct system *sys) {
    if (!image || !sys || !sys->bs || !sys->in || !sys->in->read || !sys->in->wait ||
        sys->header.signature != 0x5453595320494249ULL || sys->header.size < sizeof(*sys) ||
        sys->bs->header.signature != 0x56524553544f4f42ULL ||
        sys->bs->header.size < sizeof(*sys->bs))
        return UNSUPPORTED;
    struct services *bs = sys->bs;
    if (!bs->wait || !bs->watchdog || bs->watchdog(0, 0x10000, 0, 0) ||
        !display_mode(&output, interface(bs, 0, &graphics_id)))
        return UNSUPPORTED;
    runtime = sys->runtime;
    book.boot = boot_label();
    if (book.boot) bind_fixture(image, bs);
    open_store(&book, &desk.draft);
    worker = worker_step(&desk.draft, 0, 1);
    paint(1);
    for (;;) {
        u64 index;
        struct key k;
        if (bs->wait(1, &sys->in->wait, &index) && bs->stall) bs->stall(16000);
        if (!sys->in->read(sys->in, &k)) {
            keypress(k);
            paint(0);
        }
    }
}
