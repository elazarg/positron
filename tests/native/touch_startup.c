/* Stand in for session.c in a temporary tree. The guest test covers real
 * activation. Here only the hardware-matched path and its errors are modeled. */
#include <assert.h>
#include <string.h>
#include "touch/pad.h"

#define LIMIT 128
#define DRIVER_SIZE 1
#define WORKSPACE_SIZE 1
#define LAYOUT_SIZE 7
#define WITH_PAD_SIZE 7
#define THINKPAD_SIZE 7
#define FIRMWARE_SIZE 4
#ifndef DASHBOARD
#define DASHBOARD 13
#endif
static u8 stage[LIMIT];
static struct service services;
struct pad_info info;
struct diagnostics health;
struct usb_caps usb_caps;
const u8 thinkpad[7]={2}, firmware[]={1,2,3,4};
u32 local_only, audio_enabled;
u64 ticks_per_ms = 1;
const u8 driver[] = {6}, workspace[] = {DASHBOARD}, layout[7] = {0}, with_pad[7] = {1};
static struct { u32 generation, trial, staged, enabled; } live;
u32 wrong_product, wake_error, reset_error, wake, reset;
static u32 rejected_frame, mouse, attached, frame, finished;

static u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }
static int modeled(struct service *s, u32 op, u32 i, u8 *p, u32 n) {
    (void)s;
    if (op==REPORT) {
        memset(p,0,n);
        if (i==14) { put(p,live.generation); return 4; }
        if (i==2) { put(p+76,reset ? reset_error : wake_error); return 128; }
        assert(i==3 && n==30);
        put(p,30); put(p+10,64); put(p+16,0x22); put(p+18,0x23);
        put(p+20,0x06cb); put(p+22,wrong_product ? 0 : 0xcd41);
        return 30;
    }
    assert(op==ACTION);
    if (i==2) assert(n==2 && p[0]==1 && p[1]==1);
    if (i==3) wake++;
    if (i==4) reset++;
    if (i==8) attached++;
    if (i==10) frame=p[0];
    if (i==11 && rejected_frame) return -1;
    if (i==12) mouse++;
    return 0;
}

static runtime *active=modeled;
static int activate(u32 companion) { if (companion) return -1; live.generation=*stage; live.trial=1; return 0; }
static void revert(void) { live.generation=1; live.trial=0; }
void finish_pairing(void) { finished++; }
int keyboard_step(void) { return 0; }
void audio_stop(void) {}
int audio_step(int play) { return play; }
