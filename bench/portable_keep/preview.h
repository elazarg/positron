#include "keep.h"
struct message {
    const char *status, *next;
};

struct message progress(const struct keep *, const struct note *);
extern struct keep request_copy;
extern int folder_changed;
unsigned copy_key(const struct desktop *, unsigned scan);
unsigned copy_tick(void);
const char *worker_status(void);
