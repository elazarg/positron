/* Direct access to the keyboard and connection boundary for the wire tests. */
#include "mailbox.h"
#include <string.h>

static struct mailbox test;

void start_editor(void) {
    memset(&test, 0, sizeof(test));
    test.owner.worker.choose = local_choice;
    link_event(&test, 1);
}

void connection(int online) { link_event(&test, online); }

int press(unsigned scan, const char *text, unsigned size) {
    if (size > MAX_TEXT) return 0;
    struct note draft = {.size = size};
    memcpy(draft.text, text, size);
    return local_key(&test, scan, &draft);
}

void packet(u32 turn, u32 pos, const u8 *data, u8 *out) {
    exchange_page(&test, turn, pos, data, out);
}
