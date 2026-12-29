#ifndef POSITRON_INPUT_H
#define POSITRON_INPUT_H
#include "access.h"

extern const struct access *io;
int load_provider(void *, struct services *, struct loaded *, owner_fn);
struct session {
    struct survey survey;
    enum source source;
    unsigned detail, watching, page, linked, paused, plug;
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

void optical(const u8 *, u8[37][37]);
int render(struct system *, const struct session *, int);
#endif
