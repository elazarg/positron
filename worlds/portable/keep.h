/* One confirmed revision in a continuing session. No transport, device or timer here. */
#ifndef POSITRON_KEEP_H
#define POSITRON_KEEP_H
#include "desktop.h"

enum keep_state { IDLE, SELECTED, QUEUED, SENT, READING, UNCERTAIN, DIFFERENT, VERIFIED };
enum step { KEEP_WAIT, PUT, CHECK };
struct worker {
    enum step (*choose)(int ready, int attempted);
};
struct proposal {
    unsigned generation, observation;
    enum step step;
};
struct keep {
    struct note snapshot;
    enum keep_state state;
    unsigned destination, revision, peer, head;
    unsigned generation, observation;
    struct worker worker;
};
enum step local_choice(int ready, int attempted);
void replace_worker(struct keep *, struct worker);
void offer(struct keep *, unsigned peer, unsigned head);
int select_store(struct keep *);
int confirm_copy(struct keep *, const struct note *);
struct proposal propose(const struct keep *);
int accept(struct keep *, struct proposal);
void unavailable(struct keep *);
int read_back(struct keep *, unsigned peer, unsigned revision, const char *, unsigned size);
int same_revision(const struct note *, const char *, unsigned size);
#endif
