/* One dedicated trial volume. All offsets are in 512-byte sectors. */
#ifndef POSITRON_MEDIA_JOURNAL_H
#define POSITRON_MEDIA_JOURNAL_H
#include "keep.h"

enum { SECTOR = 512, FIRST = 64, SECOND = 96, REVISION = 128, SECTORS = 17 };
enum attachment { ORIGINAL, PROBE_FAILED, REATTACHED };
enum result {
    NO_STORE,
    EMPTY,
    BAD_LOG,
    REVISION_ONLY,
    ISSUE_FAILED,
    WITHHELD,
    MISSING,
    PARTIAL,
    UNREADABLE,
    CONFLICT,
    MATCH
};
struct workspace {
    struct keep request;
    unsigned long long boot, origin;
    unsigned char saved[32], pending[32], verified[32];
    unsigned sequence;
    enum result result;
    enum attachment attachment;
    int recovered, fallback, dirty, save_failed, checking, issue_error;
};
extern const unsigned char trial_id[16];
extern const unsigned direct_usb;
extern void (*input_turn)(int before);
int read_slot(unsigned sector, void *data);
int write_slot(unsigned sector, const void *data);
int transport_ready(void);
int probe_available(void);
int begin_probe(void);
int end_probe(int accept);
int can_reconnect(const struct workspace *);
int finish_usb(void);
void open_store(struct workspace *, struct note *);
void media_key(struct workspace *, const struct note *, unsigned scan);
int can_finish(const struct workspace *);
int check_store(const struct workspace *, const struct note *);
#endif
