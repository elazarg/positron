/* The public enrollment challenge is also used by the optional speaker.
 * Keep byte four nonzero. Only the normal authenticated exchange can
 * mark the operator present or extend the connection. */
#include "../ble/tones.c"
#pragma code_seg(".startup")
u32 provisioned(const u8 *q,u32 n,u8 *reply) {
    if (!audio_enabled || local_only || n!=5 || q[4]!=2 || word(q)!=0x4f50 || word(q+2)!=0x3153) return exchange(q,n,reply);
    copy(reply,q,5);
    copy(reply+5,frame+4,20);
    return 25;
}
