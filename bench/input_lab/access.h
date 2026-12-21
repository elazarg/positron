/* The lab selects a source. The provider describes anonymous fields and
 * returns packets. It never sees the rule's scores, decisions or actions. */
#ifndef POSITRON_INPUT_ACCESS_H
#define POSITRON_INPUT_ACCESS_H
#include "monitor.h"
#include "trial.h"

struct diagnostic {
    const char *step, *ownership;
    u64 status;
    u32 detail;
    u32 waiting, still, errors;
    unsigned denied;
};
struct packet {
    u8 data[MAX_PACKET];
    unsigned bytes;
};
enum handback { UNCHANGED_OWNER, RETURNED, REMOVED, UNCONFIRMED };

struct access {
    struct diagnostic *reply;
    const enum handback *returned;
    void (*inspect)(struct survey *);
    const char *(*begin)(enum source, struct layout *);
    int (*offered)(void);
    const char *(*handoff)(struct layout *, int);
    int (*borrowed)(void);
    int (*receive)(struct packet *);
    int (*valid)(void);
    int (*detach)(void);
    int (*finish)(void);
    const char *(*arm)(struct layout *);
    int (*arrived)(unsigned *, const char **);
};
struct access_request {
    u64 abi;
    owner_fn query;
    const struct access *result;
};
#define ACCESS_ABI 0x324f49534f50ULL

extern struct diagnostic diagnostic;
extern enum handback handback;
const char *offer_mouse(struct services *, void *, void *, struct diagnostic *);
int standalone(struct services *, void *, struct usb *);
int offered(void);
int borrowed(void);
void cancel_offer(void);
int borrow_mouse(struct services *, void *, struct diagnostic *);
enum handback return_mouse(struct services *);
void setup(struct services *, void *, owner_fn);
void inspect(struct survey *);
const char *begin(enum source, struct layout *);
const char *handoff(struct layout *, int);
int receive(struct packet *);
int detach(void);
int valid(void);
#endif
