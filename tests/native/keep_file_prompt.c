/* No firmware reset until a second visible key and a fresh storage check. */
#include <assert.h>
#include <string.h>
#include "driver.h"
#include "../../bench/keep_media/journal.h"

static int ending, locked, image, calls, ready;
static struct workspace book;
static struct note note;
#ifdef ACTIVE_NOTE
#include "../../bench/keep_file/active/option.h"
#include "keep_file_route.h"
int retry_sync;
static int reads, valid, flush_ok, lose_reset;
static struct reset_table rt;
static struct system sys;
static u32 action_requested;

int check_store(const struct workspace *w, const struct note *draft) {
    assert(w == &book && draft == &note && !request_off.detached && !reads++);
    return valid;
}

int sync_file(void *parent) {
    assert(parent == &image && request_off.detached && !calls++);
    if (lose_reset == 1) rt.reset = 0;
    if (lose_reset == 2) sys.runtime = 0;
    fault = on_sync;
    retry_sync = 0;
    return flush_ok;
}

static void reset(u32 kind, u64 status, u64 n, const void *data) {
    assert(reads == 1 && calls == 1 && flush_ok && valid && action_requested == ~0u);
    assert(request_off.detached && !status && !n && !data);
    action_requested = kind;
}
#else
#include "../../bench/keep_file/power/prompt.h"
static int end_storage(const struct workspace *w, const struct note *draft, int restart) {
    assert(!restart && w == &book && draft == &note && !calls++);
    return RETURNED;
}
#endif

int can_finish(const struct workspace *w) { return !w->dirty && w->result == MATCH; }
int transport_ready(void) { return ready; }

static void start(void) {
    ending = locked = calls = 0;
    editor_image = &image;
    request_off.detached = 0;
    book = (struct workspace){.sequence = 2, .result = MATCH};
    ready = 1;
    editor_sys = 0;
#ifdef ACTIVE_NOTE
    reads = retry_sync = lose_reset = 0;
    init_order();
    valid = flush_ok = 1;
    action_requested = ~0u;
    rt = (struct reset_table){.header = {.signature = 0x56524553544e5552ULL, .size = sizeof(rt)},
                              .reset = reset};
    sys.runtime = &rt;
    editor_sys = &sys;
#endif
}

static int key(u16 scan, u16 code, int visible) {
    return power_key((struct key){scan, code}, visible, &book, &note);
}

static void prompt(void) {
    assert(key(20, 0, 1) && !calls && !request_off.detached);
    assert(strstr(power_text(), "P  Power off"));
#ifdef ACTIVE_NOTE
    assert(ending == RESTART && strstr(power_text(), "R  Restart"));
#else
    assert(ending == POWER && !strstr(power_text(), "Restart"));
#endif
}

#ifdef ACTIVE_NOTE
static void moved(void) {
    check_order();
    for (int i = 1; i < LAST_FAULT; ++i) {
        start();
        fault = i;
        assert(key(20, 0, 1) && ending == POWER && !strstr(power_text(), "Restart"));
        assert(strstr(power_text(), "USB boot unverified") && strstr(power_text(), "P  Power off"));
        fault = NORMAL;
        assert(key(0, 'R', 1) && !ending && !reads && !calls && action_requested == ~0u);
        prompt();
        fault = i;
        assert(key(0, 'r', 1) && ending == POWER && !reads && !calls && !request_off.detached);
        assert(action_requested == ~0u && key(0, 'p', 1) && action_requested == 2);

        start();
        prompt();
        on_sync = i;
        assert(key(0, 'R', 1) && ending == ROUTE_LOST && calls == 1 && request_off.detached);
        assert(strstr(power_text(), "Restart cancelled") && action_requested == ~0u);
    }
}
#endif

int main(void) {
    start();
    assert(!key(0, 'r', 1) && !key(0, 'p', 1) && !calls);
    assert(key(20, 0, 0) && !ending);
    for (int i = 0; i < 4; ++i) {
        start();
        if (i == 0) locked = 1;
        if (i == 1) ready = 0;
        if (i == 2) book.dirty = 1;
        if (i == 3) book.result = PARTIAL;
        assert(key(20, 0, 1) && ending == (i == 2 ? UNSAVED : CANNOT));
        assert(key(0, 'r', 1) && !ending && !calls);
    }
    for (const char *p = "rRpP"; *p; ++p) {
        start();
        prompt();
        assert(key(0, *p, 0) && !ending && !calls);
        prompt();
        assert(key(23, *p, 1) && !ending && !calls);
        prompt();
        assert(key(0, *p, 1));
        int restart = *p == 'r' || *p == 'R';
#ifdef ACTIVE_NOTE
        assert(calls == 1 && action_requested == (restart ? 0u : 2u) && ending == RETURNED);
#else
        assert(calls == !restart && ending == (restart ? 0 : RETURNED));
#endif
    }
#ifdef ACTIVE_NOTE
    moved();
    for (int i = 0; i < 5; ++i) {
        start();
        prompt();
        if (i == 0) rt.reset = 0;
        if (i == 1) valid = 0;
        if (i == 2) flush_ok = 0;
        if (i >= 3) lose_reset = i - 2;
        assert(key(0, 'r', 1) && action_requested == ~0u);
        assert(ending == (i < 2 ? USB_REFUSED : USB_UNCERTAIN));
        assert(calls == (i >= 2) && reads == (i >= 1));
        assert(request_off.detached == (i >= 2));
        assert(strstr(power_text(), i < 2 ? "Request cancelled" : "No restart"));
    }
    start();
    retry_sync = request_off.detached = book.dirty = 1;
    ending = USB_UNCERTAIN;
    after_key(&book, 14, 1);
    after_key(&book, 15, 0);
    assert(!calls && request_off.detached && retry_sync);
    after_key(&book, 15, 1);
    assert(calls == 1 && !ending && !request_off.detached && !synced && !retry_sync);
#endif
}
