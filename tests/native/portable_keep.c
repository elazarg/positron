/* A real desktop and disposable decision workers, with no firmware headers. */
#include "keep.h"
#include <assert.h>
#include <string.h>

static void type(struct desktop *d, const char *s) {
    while (*s)
        assert(action(d, *s++) == REDRAW);
}

static enum step always_put(int ready, int attempted) {
    (void)ready;
    (void)attempted;
    return PUT;
}

static void continuity(void) {
    struct desktop d = {0};
    struct keep k = {.worker = {local_choice}};
    assert(!select_store(&k));
    type(&d, "\nsun");
    assert(!confirm_copy(&k, &d.draft));
    offer(&k, 7, 1);
    assert(!select_store(&k));
    offer(&k, 7, 0);
    assert(select_store(&k) && select_store(&k) && !confirm_copy(&k, &d.draft));
    assert(select_store(&k) && confirm_copy(&k, &d.draft));
    assert(!select_store(&k) && !confirm_copy(&k, &d.draft));
    assert(!accept(&k, propose(&k)) && k.state == QUEUED);
    type(&d, "ri");
    assert(action(&d, 27) == REDRAW && action(&d, '\t') == REDRAW);
    assert(action(&d, 'r') == REFRESH);
    observe(&d, &(struct inventory){0});
    assert(action(&d, 27) == REDRAW && d.draft.cursor == 5);
    type(&d, "se");
    assert(same_revision(&d.draft, "sunrise", 7) && same_revision(&k.snapshot, "sun", 3));

    offer(&k, 8, 0);
    replace_worker(&k, (struct worker){always_put});
    assert(!accept(&k, propose(&k)));
    offer(&k, 7, 0);
    struct proposal delayed = propose(&k);
    offer(&k, 0, 0);
    offer(&k, 7, 0);
    assert(!accept(&k, delayed));
    delayed = propose(&k);
    replace_worker(&k, (struct worker){local_choice});
    assert(!accept(&k, delayed));
    struct proposal valid = propose(&k);
    assert(valid.step == PUT && accept(&k, valid) && k.state == SENT);
    assert(!accept(&k, valid) && !read_back(&k, 7, 1, "sun", 3));
    delayed = propose(&k);
    replace_worker(&k, (struct worker){always_put});
    assert(!accept(&k, delayed) && !accept(&k, propose(&k)));
    replace_worker(&k, (struct worker){local_choice});
    offer(&k, 0, 0);
    assert(k.state == UNCERTAIN && !accept(&k, propose(&k)));
    offer(&k, 7, 0); /* An apparently empty store must never authorize a retry. */
    valid = propose(&k);
    assert(valid.step == CHECK && accept(&k, valid));
    assert(!read_back(&k, 8, 1, "sun", 3) && !read_back(&k, 7, 2, "sun", 3));
    assert(!read_back(&k, 7, 1, 0, 3) && k.state == READING);
    unavailable(&k);
    assert(k.state == UNCERTAIN && !read_back(&k, 7, 1, "sun", 3));
    offer(&k, 7, 1);
    assert(accept(&k, propose(&k)) && read_back(&k, 7, 1, "sun", 3));
    assert(k.state == VERIFIED && !read_back(&k, 7, 1, "sin", 3));
    type(&d, "!");
    assert(same_revision(&d.draft, "sunrise!", 8) && same_revision(&k.snapshot, "sun", 3));
    offer(&k, 7, 0);
    assert(!accept(&k, propose(&k)) && k.state == VERIFIED);
}

static void boundaries(void) {
    struct note n = {0};
    struct keep k = {.worker = {local_choice}};
    offer(&k, 1, 0);
    assert(select_store(&k) && !confirm_copy(&k, &n));
    n.size = MAX_TEXT + 1;
    assert(!confirm_copy(&k, &n));
    n.size = MAX_TEXT;
    memset(n.text, 'x', n.size);
    assert(confirm_copy(&k, &n));
    struct keep changed = k;
    offer(&changed, 1, 1);
    assert(changed.state == DIFFERENT && !accept(&changed, propose(&changed)));
    offer(&k, 1, 0);
    assert(accept(&k, propose(&k)) && accept(&k, propose(&k)));
    struct keep shortened = k;
    assert(read_back(&shortened, 1, 1, n.text, MAX_TEXT - 1) && shortened.state == DIFFERENT);
    n.text[MAX_TEXT - 1] = 'y';
    assert(read_back(&k, 1, 1, n.text, MAX_TEXT) && k.state == DIFFERENT);
    offer(&k, 1, 0);
    assert(!accept(&k, propose(&k)));
}

int main(void) {
    continuity();
    boundaries();
}
