/* Exercise the exact EFI owner's journal with synthetic sectors. */
#include <assert.h>
#include <string.h>

#include "../../bench/keep_media/journal.c"

const byte trial_id[16] = {1};
static struct record a, b, revision;
static unsigned limit, torn, fail_read, writes;
static struct workspace w;
static struct note draft;

static struct record *region(unsigned sector) {
    assert(sector == FIRST || sector == SECOND || sector == REVISION);
    return sector == FIRST ? &a : sector == SECOND ? &b : &revision;
}

int read_slot(unsigned sector, void *data) {
    if (sector == fail_read) return 0;
    memcpy(data, region(sector), sizeof(a));
    return 1;
}

int write_slot(unsigned sector, const void *data) {
    ++writes;
    unsigned count = torn == sector ? limit : SECTORS;
    memcpy(region(sector), data, count * SECTOR);
    return count == SECTORS;
}

static void boot(unsigned id) {
    w = (struct workspace){.boot = id};
    draft = (struct note){0};
    writes = 0;
    open_store(&w, &draft);
    assert(!writes);
}

static void fresh(void) {
    a = b = revision = (struct record){0};
    torn = fail_read = 0;
    boot(11);
    assert(w.result == EMPTY && !draft.size);
}

static void type(const char *text) {
    draft = (struct note){0};
    draft.size = draft.cursor = strlen(text);
    memcpy(draft.text, text, draft.size);
    w.dirty = 1;
}

static void key(unsigned scan) { media_key(&w, &draft, scan); }

static void confirm(void) {
    type("sun");
    key(12);
    assert(!writes && w.request.state == SELECTED);
    key(13);
}

static void no_replay(void) {
    key(12);
    key(13);
    key(15);
    assert(!writes);
}

static void cuts(void) {
    for (limit = 0; limit <= SECTORS; ++limit) {
        fresh();
        torn = FIRST;
        confirm();
        assert(writes == (limit == SECTORS ? 2U : 1U));
        boot(12);
        assert(w.result == (limit == SECTORS ? MATCH : limit ? BAD_LOG : EMPTY));
        if (limit) no_replay();

        fresh();
        torn = REVISION;
        confirm();
        assert(writes == 2);
        boot(12);
        assert(w.result == (limit == SECTORS ? MATCH : limit ? PARTIAL : MISSING));
        assert(w.sequence == 1 && same_revision(&draft, "sun", 3));
        no_replay();

        fresh();
        confirm();
        type("sunrise");
        draft.cursor = 3;
        key(14);
        assert(w.sequence == 2);
        type("sun rise");
        torn = FIRST;
        key(14);
        boot(12);
        assert(w.result == MATCH);
        if (limit < SECTORS) {
            assert(w.sequence == 2 && draft.cursor == 3 && same_revision(&draft, "sunrise", 7));
            assert(!!w.fallback == !!limit);
        } else
            assert(w.sequence == 3 && same_revision(&draft, "sun rise", 8));
        no_replay();
    }
}

static void seal(struct record *r) { sha256((const byte *)r, sizeof(*r) - 32, r->digest); }

static void damage(void) {
    fresh();
    confirm();
    struct record good = a;
    for (unsigned n = 0; n < 13; ++n) {
        a = good;
        switch (n) {
        case 0:
            a.cursor = a.length + 1;
            break;
        case 1:
            a.length = MAX_TEXT + 1;
            break;
        case 2:
            a.size = MAX_TEXT + 1;
            break;
        case 3:
            a.owner[0]++;
            break;
        case 4:
            a.sequence = 2;
            break;
        case 5:
            a.revision = 2;
            break;
        case 6:
            a.draft[1] = 1;
            break;
        case 7:
            a.snapshot[0] = 0;
            break;
        case 8:
            a.sector = SECOND;
            break;
        case 9:
            a.padding[0]++;
            break;
        case 10:
            a.boot = 0;
            break;
        case 11:
            a.boot = 12;
            break;
        case 12:
            a.draft[7] = 'a';
            break;
        }
        seal(&a);
        boot(12);
        assert(w.result == BAD_LOG && !draft.size);
        no_replay();
    }
    a = good;
    revision.digest[0] ^= 1;
    boot(12);
    assert(w.result == PARTIAL);
    no_replay();
    revision.snapshot[1] = 'k';
    seal(&revision);
    boot(12);
    assert(w.result == CONFLICT);
    no_replay();
}

static void stale(void) {
    fresh();
    confirm();
    type("sunrise");
    key(14);
    boot(12);
    b.draft[0] = 'S';
    seal(&b);
    type("another text");
    key(14);
    assert(!writes && w.save_failed);

    a.snapshot[0] = 'm';
    seal(&a);
    boot(13);
    assert(w.result == BAD_LOG);
    no_replay();
    a.snapshot[0] = 's';
    a.sequence = 5;
    seal(&a);
    boot(13);
    assert(w.result == BAD_LOG);
    no_replay();
    a = (struct record){0};
    fail_read = FIRST;
    boot(14);
    assert(w.result == NO_STORE && !draft.size);
    no_replay();
    fail_read = REVISION;
    boot(15);
    assert(w.result == UNREADABLE && w.request.state == UNCERTAIN);
    fail_read = 0;
    key(15);
    assert(!writes && w.result == MATCH);
    b.sequence = ~0U - 1;
    seal(&b);
    boot(16);
    type("near limit");
    key(14);
    assert(w.sequence == ~0U && writes == 1);
    type("limit");
    key(14);
    assert(w.save_failed && writes == 1);
}

static void extremes(void) {
    fresh();
    key(12);
    key(13);
    assert(!writes && w.result == EMPTY);
    key(12);
    assert(w.request.state == IDLE);
    key(12);
    memset(draft.text, 'x', MAX_TEXT);
    draft.size = draft.cursor = MAX_TEXT;
    key(13);
    assert(writes == 2 && w.result == MATCH);
    boot(12);
    assert(w.result == MATCH && draft.size == MAX_TEXT && draft.cursor == MAX_TEXT);
    type("");
    key(14);
    assert(writes == 1);
    boot(13);
    assert(!draft.size && w.request.snapshot.size == MAX_TEXT && w.result == MATCH);
    no_replay();
}

int main(void) {
    cuts();
    damage();
    stale();
    extremes();
}
