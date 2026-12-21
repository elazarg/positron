#ifndef POSITRON_INPUT_H
#define POSITRON_INPUT_H
#include "driver.h"
#include "monitor.h"
#include "trial.h"

enum source { MENU, TOUCH, USB_RAW, SIMPLE, ABSOLUTE, SOURCES };
enum { ROUTES = 16 };
struct route {
    struct guid id;
    const char *ownership;
    u32 index, revision, bus, matches, addresses, address, configuration, available, pci;
};
struct survey {
    struct route route[ROUTES];
    unsigned catalogs, partial, shown;
    unsigned found[SOURCES], candidates, incomplete, i2c;
    u8 links[LINKS];
};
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

extern const struct guid i2c_id;
const char *owner(struct services *, void *, const struct guid *);
void describe_i2c(struct services *, struct survey *);
void setup(struct services *, void *);
void inspect(struct survey *);
const char *begin(enum source, struct trial *);
int receive(struct packet *);
int detach(void);
int valid(void);
int render(struct system *, const struct session *, int);
#endif
