#include "transition.h"

struct diagnostics health = {.version = 0x32444150}; /* PAD2 */
static u8 key[16], receipt[16], cache[RESPONSE];
static u32 sequence, cached;
void seed_init(const u8 *secret) {
    revert();
    services = (struct service){&info,ticks_per_ms,plot,pci,console_byte};
    live.enabled = !!live_pages;
    live.staged = 0;
    copy(key,secret,16);
    copy(health.source,(const u8 *)BLE_SOURCE_ID,16);
    for (u32 i = 0; i < 16; i++) receipt[i] = 0;
    sequence = 1;
    active(&services,START,0,0,0);
}
int waiting(void) { return 0; }
void local_pause(void) { if (live.trial == 1) revert(); foreground()(&services,PAUSE,0,0,0); }
void local_key(u8 c) { if (local_only || live.trial == 1) console_byte(c); else foreground()(&services,KEY,c,0,0); }
void aux_input(u8 c) { if (!local_only) foreground()(&services,AUX,c,0,0); }

/* Sequence zero can only copy resident state. Never call a runtime here. */
static int status(u32 page, u8 *dst) {
    if (page < 2) { u32 n = page ? 128 : 4; copy(dst,(u8 *)&health,n); return n; }
    if (page == 15) { copy(dst,(u8 *)&media_status,4); return 4; }
    if (page == 13) { copy(dst,(u8 *)&live,sizeof(live)); return sizeof(live); }
    return -1;
}

u32 exchange(const u8 *q, u32 n, u8 *reply) {
    if (local_only || n < 23 || n > REQUEST) return 0;
    u8 buf[REQUEST+1], tag[16];
    buf[0] = 'Q';
    copy(buf+1,q,n-16);
    sign_packet(key,buf,n-15,tag);
    if (!equal(tag,q+n-16)) return 0;
    if (sequence > 1 && equal(receipt,tag)) { copy(reply,cache,cached); return cached; }
    u32 seq = number(q), offset = word(q+5), op = q[4];
    int query = op == 15 && n == 39 && offset >= 2 && offset != 13 && offset != 15 && offset != UPLOAD;
    int size = !op && !seq && n == 39 ? status(offset == UPLOAD ? 0 : offset, reply+32) : -1;
    if (seq == sequence && seq != ~0u &&
        (query || (op == 12 && live.trial != 1 &&
          !(offset >= 32768 ? active : foreground())(&services,ACTION,offset,(u8 *)q+7,n-23)) ||
         (op == 13 && !update(offset,q+7,n-23)))) {
        /* A callback can act before returning an error. Receipt every dispatch. */
        runtime *target = offset == 14 || offset >= 24 ? active : foreground();
        size = query ? target(&services,REPORT,offset,reply+32,BLOCK) : 0;
        sequence++;
        copy(receipt,tag,16);
    }
    /* An error or oversized response has a rejection bit and no body. */
    u32 header[4] = {sequence, (u32)size > BLOCK, 0, 0};
    copy(reply,(const u8 *)header,sizeof(header));
    copy(reply+16,receipt,16);
    u32 m = 32 + (header[1] ? 0 : size);
    buf[0] = 'R';
    copy(buf+1,tag,16);
    copy(buf+17,reply,m);
    sign_packet(key,buf,17+m,reply+m);
    if (sequence > 1 && equal(receipt,tag)) {
        cached = m+16;
        copy(cache,reply,cached);
    }
    return m+16;
}
