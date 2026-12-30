/* Exercise the exact EFI owner's journal with synthetic sectors. */
#include <assert.h>
#include <string.h>

#include "../../bench/keep_media/journal.c"
#include "../../gate/x86/portable/efi.h"
#include "../../bench/keep_media/finish.h"

const byte trial_id[16] = {1};
const unsigned direct_usb = 1;
static struct record a, b, revision;
static unsigned limit, torn, fail_read, fail_after, fail_flush, writes, reads;
static struct workspace w;
static struct note draft;
static int online = 1, probing, available = 1;
static unsigned lose;
static unsigned edit_on_call;

/* Model a turn of the real editor before a command returns. */
static void edit_during_io(void) {
    if (edit_on_call && !--edit_on_call) {
        draft.text[draft.size++] = 'x';
        draft.cursor = 1;
        w.dirty = 1;
    }
}

static struct record *region(unsigned sector) {
    assert(sector == FIRST || sector == SECOND || sector == REVISION);
    return sector == FIRST ? &a : sector == SECOND ? &b : &revision;
}

int read_slot(unsigned sector, void *data) {
    ++reads;
    edit_during_io();
    if (sector == fail_read) return 0;
    memcpy(data, region(sector), sizeof(a));
    return 1;
}

int write_slot(unsigned sector, const void *data) {
    assert(online && !probing);
    ++writes;
    edit_during_io();
    unsigned count = torn == sector ? limit : SECTORS;
    memcpy(region(sector), data, count * SECTOR);
    if (sector == lose) {
        online = 0;
        return 0;
    }
    if (sector == fail_after) fail_read = sector;
    return count == SECTORS && sector != fail_flush;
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
    torn = fail_read = fail_after = fail_flush = 0;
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

static void revision_only(void) {
    fresh();
    confirm();
    type("sunrise");
    draft.cursor = 1;
    key(14);
    assert(w.sequence == 2 && can_finish(&w));
    a = b = (struct record){0};
    struct record saved = revision;
    boot(12);
    assert(w.result == REVISION_ONLY && w.origin == 11 && !w.sequence && !w.recovered);
    assert(same_revision(&draft, "sun", 3) && draft.cursor == 3);
    assert(w.request.state == IDLE && !w.request.peer && !w.request.snapshot.size);
    assert(!w.request.destination && !w.request.revision && !w.request.head);
    assert(blank(w.saved, sizeof(w.saved)) && blank(w.verified, sizeof(w.verified)));
    reads = 0;
    for (int edit = 0; edit < 2; ++edit) {
        if (edit) type("new");
        no_replay();
        key(14);
        assert(!can_finish(&w) && !check_store(&w, &draft) && !can_reconnect(&w));
        assert(!reads && !writes && w.result == REVISION_ONLY && !w.sequence);
        assert(same_revision(&draft, edit ? "new" : "sun", 3));
    }
    assert(!memcmp(&saved, &revision, sizeof(saved)));

    boot(11);
    assert(w.result == BAD_LOG && !draft.size); /* Same boot. */
    for (int i = 0; i < 3; ++i) {
        fail_read = i == 0 ? FIRST : i == 1 ? SECOND : REVISION;
        boot(12);
        assert(!draft.size && !w.origin && !can_finish(&w));
        no_replay();
    }
    fail_read = 0;
    for (int i = 0; i < 2; ++i) {
        struct record *slot = i ? &a : &b;
        slot->padding[0] = 1;
        boot(12);
        assert(w.result == BAD_LOG && !draft.size && !w.origin);
        no_replay();
        slot->padding[0] = 0;
    }
    for (int i = 0; i < 12; ++i) {
        revision = saved;
        switch (i) {
        case 0:
            revision.owner[0]++;
            break;
        case 1:
            revision.boot = 0;
            break;
        case 2:
            revision.revision = 2;
            break;
        case 3:
            revision.sequence = 3;
            break;
        case 4:
            revision.sector = FIRST;
            break;
        case 5:
            revision.cursor = 1;
            break;
        case 6:
            revision.snapshot[1] = 0;
            break;
        case 7:
            revision.size = MAX_TEXT + 1;
            break;
        case 8:
            revision.draft[0] = 'x';
            break;
        case 9:
            revision.padding[0] = 1;
            break;
        case 10:
            revision.length = 1;
            revision.draft[0] = 'x';
            break;
        case 11:
            revision.digest[31] ^= 1;
            break;
        }
        if (i != 11) seal(&revision);
        boot(12);
        assert(w.result == BAD_LOG && !draft.size && !w.origin);
        no_replay();
    }
    revision = saved;
    revision.size = MAX_TEXT;
    memset(revision.snapshot, 'm', MAX_TEXT);
    revision.snapshot[MAX_TEXT - 1] = '\n';
    seal(&revision);
    boot(12);
    assert(w.result == REVISION_ONLY && draft.cursor == MAX_TEXT);
    assert(same_revision(&draft, revision.snapshot, MAX_TEXT));
    no_replay();
}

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

static void editing(void) {
    /* First F3 has three preflight reads, a journal write and readback,
     * then a separate read, write and verification for the revision. */
    for (unsigned i = 1; i <= 8; ++i) {
        fresh();
        edit_on_call = i;
        confirm();
        assert(!edit_on_call && w.sequence == 1 && w.result == MATCH && w.dirty);
        assert(!can_finish(&w) && draft.cursor == 1 && same_revision(&draft, "sunx", 4));
        assert(valid(&a, FIRST) && a.cursor == 3 && a.length == 3 && !memcmp(a.draft, "sun", 3));
        assert(valid(&revision, REVISION) && revision.size == 3 && !memcmp(revision.snapshot, "sun", 3));
        boot(12);
        assert(w.result == MATCH && draft.cursor == 3 && same_revision(&draft, "sun", 3));
    }
    for (unsigned i = 1; i <= 4; ++i) {
        fresh();
        confirm();
        type("sunrise");
        draft.cursor = 3;
        edit_on_call = i;
        key(14);
        assert(!edit_on_call && w.sequence == 2 && w.dirty && !w.save_failed);
        assert(draft.cursor == 1 && same_revision(&draft, "sunrisex", 8));
        assert(valid(&b, SECOND) && b.cursor == 3 && b.length == 7 && !memcmp(b.draft, "sunrise", 7));
        key(14);
        assert(can_finish(&w) && w.sequence == 3 && !w.dirty);
        boot(12);
        assert(w.result == MATCH && draft.cursor == 1 && same_revision(&draft, "sunrisex", 8));
        assert(same_revision(&w.request.snapshot, "sun", 3));
    }
}

static void rechecks(void) {
    fresh();
    fail_after = FIRST;
    confirm();
    assert(writes == 1 && w.checking && !w.sequence && w.request.state == SENT);
    type("sunrise");
    key(15);
    key(13);
    key(14);
    assert(writes == 1 && w.checking && !w.sequence);
    fail_after = fail_read = 0;
    reads = 0;
    key(15);
    assert(reads == 2 && writes == 1 && w.result == WITHHELD && w.sequence == 1);
    assert(!w.checking && w.dirty && same_revision(&draft, "sunrise", 7));
    key(14);
    assert(writes == 2 && !w.dirty && w.result == WITHHELD && w.sequence == 2);
    fail_read = SECOND;
    key(13);
    assert(writes == 2 && w.result == WITHHELD);
    fail_read = 0;
    key(13);
    key(13);
    key(15);
    assert(writes == 3 && w.result == MATCH && revision.sequence == 1);
    assert(!revision.length && !memcmp(revision.snapshot, "sun", 3));

    type("sun rise");
    fail_after = FIRST;
    key(14);
    assert(writes == 4 && w.checking && w.save_failed && w.sequence == 2);
    fail_after = fail_read = 0;
    draft.cursor = 4;
    struct record prior = b, next = a;
    for (int n = 0; n < 5; ++n) {
        a = next;
        b = prior;
        switch (n) {
        case 0:
            a.cursor--;
            seal(&a);
            break;
        case 1:
            b.draft[0] = 'S';
            seal(&b);
            break;
        case 2:
            b = (struct record){0};
            break;
        case 3:
            a = (struct record){0};
            break;
        case 4:
            a.boot++;
            seal(&a);
            break;
        }
        key(15);
        key(14);
        assert(writes == 4 && w.sequence == 2 && w.checking && draft.cursor == 4);
    }
    a = next;
    key(15);
    assert(writes == 4 && w.dirty && draft.cursor == 4 && w.sequence == 3);
    assert(!w.save_failed && !w.checking);
    key(14);
    assert(!w.dirty && writes == 5 && w.sequence == 4);
    boot(12);
    assert(w.result == MATCH && draft.cursor == 4 && same_revision(&draft, "sun rise", 8));

    fresh();
    fail_after = FIRST;
    confirm();
    fail_after = fail_read = 0;
    key(15);
    assert(!w.dirty && w.result == WITHHELD);
    boot(12);
    assert(w.result == MISSING);
    no_replay();

    fresh();
    fail_flush = FIRST;
    confirm();
    assert(valid(&a, FIRST) && !w.checking && w.result == ISSUE_FAILED);
    writes = 0;
    no_replay();
    fresh();
    confirm();
    fail_flush = SECOND;
    type("sunrise");
    key(14);
    assert(valid(&b, SECOND) && !w.checking && w.save_failed);
    fail_flush = 0;
    key(15);
    key(14);
    assert(writes == 3 && w.save_failed && w.sequence == 1);
}

static int stop_ok, reset_count, stop_count;
static int mouse_stopped, mouse_calls;
static u32 reset_kind;
int transport_ready(void) { return online; }
int probe_available(void) { return available; }
int begin_probe(void) {
    assert(!online && !probing);
    probing = 1;
    return 1;
}
int end_probe(int accept) {
    assert(probing && !online);
    probing = 0;
    online = accept;
    return accept;
}

static void reconnects(void) {
    fresh();
    confirm();
    type("sunrise");
    key(14);
    type("sun rise");
    lose = FIRST;
    key(14);
    lose = 0;
    assert(w.sequence == 2 && w.checking && w.save_failed && !online);
    struct record prior = b, next = a, original = revision;
    type("later");
    draft.cursor = 2;
    reads = writes = 0;
    available = 0;
    key(15);
    available = 1;
    w.issue_error = 1;
    key(15);
    w.issue_error = 0;
    assert(!reads && !writes);
    for (unsigned i = 0; i < 7; ++i) {
        a = next;
        b = prior;
        revision = original;
        switch (i) {
        case 0:
            a.boot++;
            seal(&a);
            break;
        case 1:
            b.cursor--;
            seal(&b);
            break;
        case 2:
            revision.boot++;
            seal(&revision);
            break;
        case 3:
            a.cursor--;
            seal(&a);
            break;
        case 4:
            fail_read = FIRST;
            break;
        case 5:
            fail_read = REVISION;
            break;
        case 6:
            b = (struct record){0};
            break;
        }
        key(15);
        key(12);
        key(13);
        key(14);
        assert(w.attachment == PROBE_FAILED && !online && !writes && w.checking && w.sequence == 2);
        assert(!probing && same_revision(&draft, "later", 5) && draft.cursor == 2);
        fail_read = 0;
    }
    b = prior;
    key(15);
    assert(online && !writes && !w.checking && w.sequence == 3 && w.dirty && !can_finish(&w));
    assert(w.attachment == REATTACHED && same_revision(&draft, "later", 5) && draft.cursor == 2);
    key(14);
    assert(writes == 1 && w.sequence == 4 && can_finish(&w));
    boot(13);
    assert(same_revision(&draft, "later", 5) && draft.cursor == 2 && w.result == MATCH);

    /* Earlier generation still intact, incomplete replacement ignored. */
    type("a different note");
    lose = torn = FIRST;
    limit = 16;
    key(14);
    lose = torn = 0;
    assert(!online && w.checking);
    writes = 0;
    key(15);
    assert(online && w.fallback && w.sequence == 4 && w.dirty && !writes);
    key(14);
    assert(writes == 1 && w.sequence == 5 && can_finish(&w));
    online = 0;
    key(15);
    assert(online && !w.dirty && w.sequence == 5 && can_finish(&w) && writes == 1);

    /* Identical live bytes cannot stand in for a lost synchronization. */
    type("same");
    lose = SECOND;
    key(14);
    lose = 0;
    assert(!online && w.checking);
    writes = 0;
    key(15);
    assert(online && w.sequence == 6 && w.dirty && !can_finish(&w) && !writes);
    online = 0;
    key(15);
    assert(online && w.sequence == 6 && w.dirty && !can_finish(&w) && !writes);
    key(14);
    assert(writes == 1 && w.sequence == 7 && can_finish(&w));

    /* An unconfirmed store cannot use the reconnect path to authorize a copy. */
    fresh();
    type("test");
    key(12);
    online = 0;
    reads = 0;
    key(15);
    key(13);
    assert(!online && !reads && !writes && !can_reconnect(&w));
    online = 1;
}
int finish_usb(void) {
    assert(online);
    ++stop_count;
    if (stop_ok) online = 0;
    return stop_ok;
}

static int pause_mouse(void) {
    assert(!online);
    ++mouse_calls;
    return mouse_stopped;
}

static void reset_guest(u32 kind, u64 status, u64 size, const void *data) {
    assert(!online && stop_ok && !status && !size && !data);
    assert(!stop_pointer || (mouse_stopped && mouse_calls == 2));
    ++reset_count;
    reset_kind = kind;
}

static void finish_controls(void) {
    static struct runtime rt = {
        .header = {.signature = 0x56524553544e5552ULL, .size = sizeof(rt)}, .reset = reset_guest};
    struct key menu = {.scan = 20}, power = {.code = 'p'}, restart = {.code = 'R'};
    fresh();
    runtime = &rt;
    online = 1;
    reads = 0;
    assert(end_key(menu, 1, &w, &draft) && ending == BLOCKED && end_status());
    assert(end_key(power, 1, &w, &draft) && !reads && !stop_count);
    confirm();
    assert(can_finish(&w));
    writes = reads = 0;
    rt.header.size--;
    assert(end_key(menu, 1, &w, &draft) && ending == EDITING && !end_status());
    rt.header.size++;
    assert(end_key(menu, 0, &w, &draft) && ending == EDITING);
    assert(end_key(menu, 1, &w, &draft) && ending == ASK);
    assert(end_key(power, 0, &w, &draft) && !stop_count);
    assert(end_key(menu, 1, &w, &draft) && ending == ASK);
    assert(end_key(menu, 1, &w, &draft) && ending == EDITING);
    assert(!end_key(power, 1, &w, &draft) && !stop_count && !reads);
    w.dirty = 1;
    assert(end_key(menu, 1, &w, &draft) && ending == UNSAVED);
    assert(end_key(restart, 1, &w, &draft) && !stop_count && !reads);
    w.dirty = 0;
    w.issue_error = 1;
    assert(!can_finish(&w));
    w.issue_error = 0;
    w.save_failed = 1;
    assert(!can_finish(&w));
    w.save_failed = 0;
    w.checking = 1;
    assert(!can_finish(&w));
    w.checking = 0;
    struct record log = a, saved = revision;
    for (int i = 0; i < 6; ++i) {
        assert(end_key(menu, 1, &w, &draft) && ending == ASK);
        if (i == 0) draft.cursor--;
        if (i == 1) draft.text[0] = 'S';
        if (i == 2) fail_read = SECOND;
        if (i == 3) {
            a.cursor--;
            seal(&a);
        }
        if (i == 4) {
            revision.boot++;
            seal(&revision);
        }
        if (i == 5) revision.snapshot[0] = 'x';
        assert(end_key(restart, 1, &w, &draft) && ending == READ_FAILED && store_stale);
        assert(!writes && !stop_count && !reset_count);
        draft.cursor = 3;
        draft.text[0] = 's';
        fail_read = 0;
        a = log;
        revision = saved;
    }
    assert(end_key(menu, 1, &w, &draft) && ending == ASK);
    assert(end_key(restart, 1, &w, &draft) && ending == SYNC_FAILED && !store_stale);
    assert(!reset_count && stop_count == 1);
    stop_ok = 1;
    stop_pointer = pause_mouse;
    assert(end_key(menu, 1, &w, &draft) && ending == ASK);
    assert(end_key(power, 1, &w, &draft) && ending == SYNC_FAILED);
    assert(!reset_count && !online && mouse_calls == 1);
    mouse_stopped = 1;
    for (int i = 0; i < 2; ++i) {
        online = 1;
        ending = EDITING;
        reads = 0;
        assert(end_key(menu, 1, &w, &draft) && ending == ASK);
        assert(end_key(i ? restart : power, 1, &w, &draft) && ending == RETURNED);
        assert(!writes && reads == 3 && reset_count == i + 1 && reset_kind == (i ? 0u : 2u));
        assert(!end_key(menu, 1, &w, &draft) && !power_available());
        stop_pointer = 0;
    }
}

int main(void) {
    cuts();
    revision_only();
    damage();
    stale();
    extremes();
    editing();
    rechecks();
    reconnects();
    finish_controls();
}
