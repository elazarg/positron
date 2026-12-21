#ifndef POSITRON_INPUT_H
#define POSITRON_INPUT_H
#include "driver.h"
#include "monitor.h"
#include "trial.h"

struct diagnostic {
    const char *step, *ownership;
    u64 status;
    u32 detail;
    u32 waiting, still, errors;
    unsigned denied;
};
extern struct diagnostic diagnostic;
struct packet {
    u8 data[MAX_PACKET];
    unsigned bytes;
};
struct session {
    struct survey survey;
    enum source source;
    unsigned detail, watching, page, linked, paused;
    const char *notice, *link_error;
    struct trial trial;
};

struct trace {
    struct stream stream;
    struct packet last;
    unsigned source;
};
extern struct trace trace;
extern struct observer *sink;
u64 stamp(void);
void clock_rate(struct services *);
void measured(u64, int);
void trace_start(const struct survey *, enum source, int);
void trace_access(const struct trial *, int);
void trace_packet(const struct packet *);
void trace_decision(const struct trial *, unsigned);

enum handback { UNCHANGED_OWNER, RETURNED, REMOVED, UNCONFIRMED };
extern enum handback handback;
const char *offer_mouse(struct services *, void *, void *);
int offered(void);
int borrowed(void);
void cancel_offer(void);
int borrow_mouse(struct services *, void *, struct diagnostic *);
enum handback return_mouse(struct services *);
void setup(struct services *, void *, owner_fn);
void inspect(struct survey *);
const char *begin(enum source, struct trial *);
const char *handoff(struct trial *, int);
int receive(struct packet *);
int detach(void);
int valid(void);
int render(struct system *, const struct session *, int);
#endif
