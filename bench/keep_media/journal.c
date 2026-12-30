/* One confirmed request, two alternating checkpoints and one immutable revision.
 * Reopen by reconstructing the request, never by restoring authority or a verdict. */
#include "journal.h"

typedef unsigned char byte;
struct record {
    byte owner[16];
    unsigned sector, sequence, revision, size, length, cursor;
    unsigned long long boot;
    char snapshot[MAX_TEXT], draft[MAX_TEXT];
    byte padding[432], digest[32];
};
_Static_assert(sizeof(struct record) == SECTORS * SECTOR, "disk layout");
void sha256(const byte *, unsigned, byte *);

static int equal(const void *a, const void *b, unsigned size) {
    const byte *p = a, *q = b;
    for (unsigned i = 0; i < size; ++i)
        if (p[i] != q[i]) return 0;
    return 1;
}

static void transfer(void *dst, const void *src, unsigned size) {
    byte *p = dst;
    const byte *q = src;
    for (unsigned i = 0; i < size; ++i)
        p[i] = q[i];
}

static int blank(const void *data, unsigned size) {
    const byte *p = data;
    for (unsigned i = 0; i < size; ++i)
        if (p[i]) return 0;
    return 1;
}

static int valid_text(const char *s, unsigned n) {
    if (n > MAX_TEXT) return 0;
    for (unsigned i = 0; i < n; ++i)
        if (s[i] != '\n' && (s[i] < ' ' || s[i] > '~')) return 0;
    return blank(s + n, MAX_TEXT - n);
}

static unsigned slot(unsigned count) { return count & 1 ? FIRST : SECOND; }

static int valid(const struct record *r, unsigned sector) {
    byte sum[32];
    sha256((const byte *)r, sizeof(*r) - sizeof(sum), sum);
    return equal(sum, r->digest, sizeof(sum)) && equal(r->owner, trial_id, 16) &&
           r->sector == sector && r->boot && r->sequence && r->revision == 1 &&
           (sector == REVISION ? r->sequence == 1 && !r->length : slot(r->sequence) == sector) &&
           r->size && valid_text(r->snapshot, r->size) && valid_text(r->draft, r->length) &&
           r->cursor <= r->length && blank(r->padding, sizeof(r->padding));
}

/* Static scratch belongs to the single writer. Recheck both slots before
 * advancing. An unreadable slot might be newer than its readable sibling. */
static _Alignas(SECTOR) struct record first, second, copy;
static const struct record *latest(int *fallback) {
    const struct record *a = valid(&first, FIRST) ? &first : 0;
    const struct record *b = valid(&second, SECOND) ? &second : 0;
    if (a && b) {
        if (a->size != b->size || !equal(a->snapshot, b->snapshot, a->size)) return 0;
        if (a->sequence > b->sequence) return a->sequence - b->sequence == 1 ? a : 0;
        return b->sequence - a->sequence == 1 ? b : 0;
    }
    if (!a || a->sequence != 1 || !blank(&second, sizeof(second))) *fallback = 1;
    return a ? a : b;
}

static int read_log(void) { return read_slot(FIRST, &first) && read_slot(SECOND, &second); }

static int empty_log(void) {
    return blank(&first, sizeof(first)) && blank(&second, sizeof(second));
}

/* There is no "verified" bit on disk. Each process, including a new boot,
 * must supply a fresh read of the other region to the portable owner. */
static void verify(struct workspace *w) {
    struct keep *k = &w->request;
    offer(k, k->destination, 1);
    if (!accept(k, propose(k))) return;
    if (!read_slot(REVISION, &copy))
        w->result = UNREADABLE;
    else if (blank(&copy, sizeof(copy)))
        w->result = MISSING;
    else if (!valid(&copy, REVISION))
        w->result = PARTIAL;
    else if (read_back(k, k->peer, copy.revision, copy.snapshot, copy.size)) {
        w->result = k->state == VERIFIED ? MATCH : CONFLICT;
        if (w->result == MATCH) transfer(w->verified, copy.digest, sizeof(w->verified));
        return;
    } else
        w->result = UNREADABLE;
    unavailable(k);
}

/* Start with new zeroed state. The full volume ID is checked on each
 * transfer. Peer 1 is the only adapter binding in this boot. */
void open_store(struct workspace *w, struct note *draft) {
    struct keep *k = &w->request;
    replace_worker(k, (struct worker){local_choice});
    if (!w->boot || !read_log()) return;
    w->result = BAD_LOG;
    if (empty_log()) {
        if (!read_slot(REVISION, &copy)) return;
        if (blank(&copy, sizeof(copy))) {
            offer(k, 1, 0);
            w->result = EMPTY;
        } else if (valid(&copy, REVISION) && copy.boot != w->boot) {
            /* This text has no checkpoint to corroborate it. Keep the request
             * empty and put the caret at the end of a new RAM draft. */
            transfer(draft->text, copy.snapshot, copy.size);
            draft->size = draft->cursor = copy.size;
            w->origin = copy.boot;
            w->result = REVISION_ONLY;
        }
        return;
    }
    const struct record *r = latest(&w->fallback);
    if (!r || r->boot == w->boot) return;
    w->origin = r->boot;
    transfer(w->saved, r->digest, sizeof(w->saved));
    draft->size = r->length;
    transfer(draft->text, r->draft, r->length);
    draft->cursor = r->cursor;
    k->snapshot.size = r->size;
    transfer(k->snapshot.text, r->snapshot, r->size);
    k->revision = r->revision;
    k->destination = 1;
    k->state = UNCERTAIN;
    w->sequence = r->sequence;
    w->recovered = 1;
    verify(w);
}

static int matches_saved(const struct workspace *w, const struct record *r) {
    return r && r->sequence == w->sequence && equal(r->digest, w->saved, sizeof(w->saved)) &&
           same_revision(&w->request.snapshot, r->snapshot, r->size);
}

static const struct record *current(const struct workspace *w) {
    int fallback = 0;
    const struct record *r = latest(&fallback);
    return matches_saved(w, r) ? r : 0;
}

static int checked(const struct workspace *w) {
    return w->result == MATCH && w->request.state == VERIFIED && w->sequence && !w->issue_error;
}

int can_finish(const struct workspace *w) {
    return checked(w) && !w->dirty && !w->checking && !w->save_failed;
}

static int original_revision(const struct workspace *w) {
    return read_slot(REVISION, &copy) && valid(&copy, REVISION) &&
           equal(w->verified, copy.digest, sizeof(w->verified));
}

/* Fresh device observations for the final key. Even if an edit failed to
 * mark the draft dirty, it cannot pass this comparison. */
int check_store(const struct workspace *w, const struct note *draft) {
    if (!can_finish(w) || !read_log()) return 0;
    const struct record *r = current(w);
    return r && draft->cursor == r->cursor && same_revision(draft, r->draft, r->length) &&
           original_revision(w);
}

static void adopt(struct workspace *w, const struct note *draft, const struct record *r) {
    w->sequence = r->sequence;
    transfer(w->saved, r->digest, sizeof(w->saved));
    w->dirty = draft->cursor != r->cursor || !same_revision(draft, r->draft, r->length);
    w->checking = w->save_failed = w->fallback = w->recovered = 0;
    w->attachment = ORIGINAL;
}

static int pending(const struct workspace *w, const struct record *r, int fallback) {
    const struct record *prior = r == &first ? &second : &first;
    return w->checking && r && !fallback && r->sequence == w->sequence + 1 && r->boot == w->boot &&
           equal(r->digest, w->pending, sizeof(w->pending)) &&
           (!w->sequence || equal(prior->digest, w->saved, sizeof(w->saved)));
}

int can_reconnect(const struct workspace *w) { return checked(w) && probe_available(); }

/* F5 on a new attachment is read-only. A late write might have advanced
 * exactly once. Never accept a different writer's newer draft or reload
 * the disk text over edits made while disconnected. */
static void reconnect(struct workspace *w, const struct note *draft) {
    if (!can_reconnect(w)) return;
    w->attachment = PROBE_FAILED;
    if (!begin_probe()) return;
    int fallback = 0;
    const struct record *r = read_log() ? latest(&fallback) : 0;
    int advanced = pending(w, r, fallback);
    int ok = (advanced || matches_saved(w, r)) && original_revision(w);
    if (!end_probe(ok) || !ok) return;
    /* Reading the same record again cannot supply a missing sync, even
     * on a second attachment with identical live text and cursor. */
    int needs_save = advanced || w->dirty;
    adopt(w, draft, r);
    w->dirty |= needs_save;
    w->fallback = fallback;
    w->attachment = REATTACHED;
}

/* Only a completed write with a failed read can get here. Never reload the
 * draft over later edits, or accept an unrelated but well-formed generation. */
static void recheck(struct workspace *w, const struct note *draft) {
    int fallback = 0;
    if (!read_log()) return;
    const struct record *r = latest(&fallback);
    if (!pending(w, r, fallback)) return;
    if (!w->sequence) w->result = WITHHELD;
    adopt(w, draft, r);
}

static int save(struct workspace *w, const struct note *draft) {
    struct record *r = &copy;
    const struct keep *k = &w->request;
    if (!valid_text(k->snapshot.text, k->snapshot.size) || !k->snapshot.size ||
        !valid_text(draft->text, draft->size) || draft->cursor > draft->size ||
        w->sequence == ~0U)
        return 0;
    /* A slow read may yield to the live editor. Capture the entire proposal
     * before the first transfer and compare with the live draft at adoption. */
    transfer(r->draft, draft->text, MAX_TEXT);
    r->length = draft->size;
    r->cursor = draft->cursor;
    if (!read_log()) return 0;
    if (w->sequence) {
        if (!current(w)) return 0;
    } else if (!empty_log() || !read_slot(REVISION, &second) || !blank(&second, sizeof(second)))
        return 0;
    transfer(r->owner, trial_id, 16);
    r->sequence = w->sequence + 1;
    r->boot = w->boot;
    r->sector = slot(r->sequence);
    r->revision = k->revision;
    transfer(r->snapshot, k->snapshot.text, MAX_TEXT);
    r->size = k->snapshot.size;
    for (unsigned i = 0; i < sizeof(r->padding); ++i)
        r->padding[i] = 0;
    sha256((const byte *)r, sizeof(*r) - sizeof(r->digest), r->digest);
    /* Keep a stopped write's exact digest for the reattachment check.
     * A failed command on a live binding still cannot authorize adoption. */
    int completed = write_slot(r->sector, r);
    if (!completed && (!w->sequence || transport_ready())) return 0;
    if (!completed || !read_slot(r->sector, &first) || !equal(&first, r, sizeof(*r))) {
        transfer(w->pending, r->digest, sizeof(w->pending));
        w->checking = 1;
        return 0;
    }
    adopt(w, draft, r);
    return 1;
}

static void publish(struct workspace *w) {
    /* Consume the live continuation before entering the adapter. A reboot
     * can restore the confirmed text but can never resume this call. */
    w->result = ISSUE_FAILED;
    copy.sector = REVISION;
    copy.sequence = 1;
    copy.length = copy.cursor = 0;
    for (unsigned i = 0; i < MAX_TEXT; ++i)
        copy.draft[i] = 0;
    sha256((const byte *)&copy, sizeof(copy) - sizeof(copy.digest), copy.digest);
    w->issue_error = !read_slot(REVISION, &second) || !blank(&second, sizeof(second)) ||
                     !write_slot(REVISION, &copy);
    verify(w);
}

static void issue(struct workspace *w, const struct note *draft) {
    struct keep *k = &w->request;
    if (w->result == WITHHELD && k->state == SENT) {
        const struct record *r = read_log() ? current(w) : 0;
        if (!r) return;
        transfer(&copy, r, sizeof(copy));
    } else {
        if (w->result != EMPTY || !confirm_copy(k, draft)) return;
        w->result = ISSUE_FAILED;
        offer(k, k->destination, 0);
        if (!accept(k, propose(k)) || !save(w, draft)) return;
    }
    publish(w);
}

void media_key(struct workspace *w, const struct note *draft, unsigned scan) {
    if (w->result == REVISION_ONLY) return;
    if (!transport_ready()) {
        if (scan == 15) reconnect(w, draft);
        return;
    }
    if (w->checking) {
        if (scan == 15) recheck(w, draft);
        return;
    }
    if (scan == 12 && w->result == EMPTY) select_store(&w->request);
    if (scan == 13) issue(w, draft);
    if (scan == 14 && w->sequence && w->dirty) w->save_failed = !save(w, draft);
    if (scan == 15 && w->sequence && w->request.state == UNCERTAIN) verify(w);
}
