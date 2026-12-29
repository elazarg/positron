/* Observe proposals and replies separately from the synchronous EFI caller. */
#include "worker.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void replies(void) {
    struct note n = {.text = "sun", .size = 3};
    struct owner o = {0};
    struct reply a, b;
    assert(request(&o, &n));
    struct choice p = choose(o.issued.turn, o.append);
    assert(p.method == FULL);
    assert(!dispatch(&o, (struct choice){p.turn, EXTEND}, &a));
    assert(!dispatch(&o, (struct choice){p.turn, 37}, &a));
    assert(dispatch(&o, p, &a) && !dispatch(&o, p, &a));
    /* A later request for the same bytes must not accept the earlier reply. */
    assert(request(&o, &n) && !dispatch(&o, p, &b));
    p = choose(o.issued.turn, o.append);
    assert(dispatch(&o, p, &b) && !finish(&o, &n, a));
    assert(finish(&o, &n, b) && !finish(&o, &n, b));
    n.text[n.size++] = '\n';
    edited(&o);
    assert(request(&o, &n));
    p = choose(o.issued.turn, o.append);
    assert(p.method == EXTEND && dispatch(&o, p, &a));
    b = a;
    b.action.method = FULL;
    assert(!finish(&o, &n, b));
    b = a;
    ++b.value.lines;
    assert(!finish(&o, &n, b) && o.phase == FAILED);
    assert(!finish(&o, &n, a)); /* Wrong count spent the turn. */
    assert(request(&o, &n) && !o.append);
    assert(dispatch(&o, choose(o.issued.turn, o.append), &a));
    --a.value.characters;
    assert(!finish(&o, &n, a) && o.phase == FAILED);
    /* Matching totals cannot certify different bytes, even without an edit event. */
    assert(request(&o, &n) && dispatch(&o, choose(o.issued.turn, o.append), &a));
    n.text[0] = 'x';
    assert(!finish(&o, &n, a));
    assert(request(&o, &n) && dispatch(&o, choose(o.issued.turn, o.append), &a));
    edited(&o); /* Also invalidate a turn if the user undoes the change. */
    assert(!finish(&o, &n, a));
    n.text[0] = (char)0xff;
    assert(!request(&o, &n));
    n.text[0] = 0;
    assert(!request(&o, &n));
    n.text[0] = 's';
    n.size = MAX_TEXT + 1;
    assert(!request(&o, &n));
    n.size = 4;
    o.issued.turn = ~0ULL;
    assert(!request(&o, &n));
}

static void during_copy(void) {
    struct desktop d = {.view = NOTE};
    struct keep k = {.worker = {local_choice}};
    assert(!strcmp(worker_step(&d.draft, 0, 1), HELP));
    for (const char *p = "sun"; *p; ++p)
        assert(action(&d, *p) == REDRAW);
    offer(&k, 1, 0);
    assert(select_store(&k) && confirm_copy(&k, &d.draft));
    offer(&k, 1, 0);
    assert(accept(&k, propose(&k)) && k.state == SENT);
    assert(strstr(worker_step(&d.draft, 16, 0), "3 characters / 1 line"));
    assert(action(&d, LEFT) && strstr(worker_step(&d.draft, 4, 0), "(full)"));
    assert(action(&d, RIGHT));
    for (const char *p = "rise"; *p; ++p) {
        assert(action(&d, *p) == REDRAW);
        assert(!strcmp(worker_step(&d.draft, 0, 1), HELP "    Draft changed. Count again."));
    }
    assert(strstr(worker_step(&d.draft, 16, 0), "7 characters / 1 line"));
    assert(k.state == SENT && accept(&k, propose(&k)));
    assert(read_back(&k, 1, 1, "sun", 3) && k.state == VERIFIED);
    assert(same_revision(&d.draft, "sunrise", 7) && d.draft.cursor == 7);
    assert(strstr(worker_step(&d.draft, 0, 0), "(extended)"));
    d.draft.text[0] = 'x'; /* Even a missed same-length replacement hides the count. */
    assert(strstr(worker_step(&d.draft, 0, 0), "Draft changed."));
    d.draft.text[0] = '\t'; /* The portable editor normally expands tabs. */
    assert(!strcmp(worker_step(&d.draft, 16, 1), HELP "    Could not verify count."));
}

int main(void) {
    replies();
    during_copy();
    /* Length-prefixed notes from the Python reference. Preserve embedded LFs. */
    struct note n = {0};
    int lo;
    while ((lo = getchar()) != EOF) {
        int hi = getchar();
        assert(hi != EOF);
        n.size = (unsigned)(lo + 256 * hi);
        assert(n.size <= MAX_TEXT && fread(n.text, 1, n.size, stdin) == n.size);
        puts(worker_step(&n, 16, 1));
    }
    assert(!ferror(stdin));
}
