#include "keep.h"

/* A worker sees only eligibility and whether a write may have landed.
 * The owner validates even a worker that ignores both inputs. */
enum step local_choice(int ready, int attempted) {
    return !ready ? KEEP_WAIT : attempted ? CHECK : PUT;
}

void replace_worker(struct keep *k, struct worker next) {
    k->worker = next;
    ++k->generation;
}

void offer(struct keep *k, unsigned peer, unsigned head) {
    ++k->observation;
    k->peer = peer;
    k->head = head;
    if (k->state == READING || (k->state == SENT && peer != k->destination)) k->state = UNCERTAIN;
    if (k->state == QUEUED && peer == k->destination && head + 1 != k->revision)
        k->state = DIFFERENT;
}

int select_store(struct keep *k) {
    if (k->state == SELECTED) {
        k->state = IDLE;
        k->destination = 0;
    } else if (k->state == IDLE && k->peer && !k->head) {
        k->destination = k->peer;
        k->revision = k->head + 1;
        k->state = SELECTED;
    } else
        return 0;
    return 1;
}

int confirm_copy(struct keep *k, const struct note *draft) {
    if (k->state != SELECTED || !draft->size || draft->size > MAX_TEXT) return 0;
    k->snapshot.size = draft->size;
    for (unsigned i = 0; i < draft->size; ++i)
        k->snapshot.text[i] = draft->text[i];
    k->state = QUEUED;
    /* Reobserve the selected store before allowing the first write. */
    offer(k, 0, 0);
    return 1;
}

static int ready(const struct keep *k) {
    return k->destination && k->peer == k->destination &&
           (k->state == QUEUED || k->state == SENT || k->state == UNCERTAIN);
}

struct proposal propose(const struct keep *k) {
    enum step choice =
        k->worker.choose ? k->worker.choose(ready(k), k->state != QUEUED) : KEEP_WAIT;
    return (struct proposal){k->generation, k->observation, choice};
}

int accept(struct keep *k, struct proposal p) {
    if (p.generation != k->generation || p.observation != k->observation || !ready(k)) return 0;
    if (p.step == PUT && k->state == QUEUED && k->head + 1 == k->revision)
        k->state = SENT; /* Record possible effect before giving bytes to the adapter. */
    else if (p.step == CHECK && (k->state == SENT || k->state == UNCERTAIN))
        k->state = READING;
    else
        return 0;
    ++k->observation;
    return 1;
}

void unavailable(struct keep *k) {
    if (k->state == READING || k->state == SENT) {
        k->state = UNCERTAIN;
        offer(k, 0, 0);
    }
}

int same_revision(const struct note *n, const char *data, unsigned size) {
    if (!data || n->size != size) return 0;
    for (unsigned i = 0; i < size; ++i)
        if (data[i] != n->text[i]) return 0;
    return 1;
}

int read_back(struct keep *k, unsigned peer, unsigned revision, const char *data, unsigned size) {
    if (k->state != READING || peer != k->destination || revision != k->revision || !data) return 0;
    k->state = same_revision(&k->snapshot, data, size) ? VERIFIED : DIFFERENT;
    return 1;
}
