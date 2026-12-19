#include "transition.h"

struct diagnostics health = {.version = 0x31444150}; /* PAD1 */
static u8 key[16], receipt[16], cache[48];
static u32 sequence;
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

static int report(u32 page, u8 *dst) {
    if (page < 2) { u32 n = page ? 128 : 4; copy(dst,(u8 *)&health,n); return n; }
    if (page == 15) { copy(dst,(u8 *)&media_status,4); return 4; }
    if (page == 13) { copy(dst,(u8 *)&live,sizeof(live)); return sizeof(live); }
    runtime *target = page == 14 || page >= 24 ? active : foreground();
    return target(&services,REPORT,page,dst,BLOCK);
}

u32 exchange(const u8 *q, u32 n, u8 *reply) {
    if (local_only || n < 23 || n > REQUEST) return 0;
    u8 buf[REQUEST+1], tag[16];
    buf[0] = 'Q';
    copy(buf+1,q,n-16);
    sign_packet(key,buf,n-15,tag);
    if (!equal(tag,q+n-16)) return 0;
    if (sequence > 1 && equal(receipt,tag)) { copy(reply,cache,48); return 48; }
    u32 seq = word(q) | word(q+2)<<16, offset = word(q+5), op = q[4];
    int size = -1;
    if (!op && !seq && n == 39) size = report(offset == UPLOAD ? 0 : offset, reply+32);
    if (seq == sequence && seq != ~0u &&
        ((op == 12 && live.trial != 1 &&
          !(offset >= 32768 ? active : foreground())(&services,ACTION,offset,(u8 *)q+7,n-23)) ||
         (op == 13 && !update(offset,q+7,n-23)))) {
        sequence++;
        copy(receipt,tag,16);
        size = 0;
    }
    if (size > BLOCK) return 0;
    for (u32 i = 0; i < 16; i++) reply[i] = 0;
    put(reply,sequence);
    put(reply+2,sequence>>16);
    reply[4] = size < 0;
    copy(reply+16,receipt,16);
    u32 m = 32 + (size > 0 ? size : 0);
    buf[0] = 'R';
    copy(buf+1,tag,16);
    copy(buf+17,reply,m);
    sign_packet(key,buf,17+m,reply+m);
    if (op && !size) copy(cache,reply,48);
    return m+16;
}
