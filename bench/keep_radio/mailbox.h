/* One outstanding portable folder frame. Only the keyboard has a draft. */
#ifndef POSITRON_KEEP_MAILBOX_H
#define POSITRON_KEEP_MAILBOX_H

#include "../input_lab/monitor.h"
#include "keep.h"

enum { HEADER = 15, BLOCK = 16, PAGE = FRAME - BLOCK, PUSH = 65536 };
struct mailbox {
    struct keep owner;
    u64 binding;
    u32 turn, number, length, sent, received, expected;
    int online, changed, resuming;
    int put_reported; /* The service acknowledged put or reported a failed read. */
    u8 request[HEADER], reply[HEADER + MAX_TEXT];
};
void link_event(struct mailbox *, int);
int local_key(struct mailbox *, unsigned, const struct note *);
void exchange_page(struct mailbox *, u32, u32, const u8[BLOCK], u8[FRAME]);
#endif
