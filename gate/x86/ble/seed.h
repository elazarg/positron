#ifndef POSITRON_SEED_H
#define POSITRON_SEED_H
#include "../boot.h"

static inline u32 word(const u8 *p) {
    return p[0] | (u32)p[1] << 8;
}
static inline void put(u8 *p, u32 n) {
    p[0] = n;
    p[1] = n >> 8;
}
static inline void copy(u8 *dst, const u8 *src, u32 n) {
    for (u32 i = 0; i < n; i++) dst[i] = src[i];
}
static inline u64 ticks(void) {
    u32 hi, lo;
    __asm__ volatile("lfence; rdtsc; lfence" : "=a"(lo), "=d"(hi) : : "memory");
    return (u64)hi << 32 | lo;
}
/* UEFI Stall is a lower bound. The shortest sample limits the effect of
 * interruptions. Keep only the measured count after ExitBootServices. */
static inline u64 calibrate_clock(u64 (*stall)(u64)) {
    if (!stall) return 0;
    u64 best = ~0ULL;
    for (u32 i = 0; i < 3; i++) {
        u64 start = ticks();
        if (stall(1000)) return 0;
        u64 delta = ticks() - start;
        if (delta < best) best = delta;
    }
    return best >= 100000 && best <= 10000000 ? best : 0;
}
extern u64 ticks_per_ms;
static inline u64 ms(u32 duration) {
    return ticks_per_ms * duration;
}
static inline void wait_ticks(u64 duration) {
    u64 start = ticks();
    while (ticks() - start < duration) __asm__ volatile("pause");
}

_Noreturn void stop(u32 code);
enum trial_result { TRIAL_NONE, TRIAL_CONFIRMED, TRIAL_ABORTED, TRIAL_LINK, TRIAL_TIMEOUT,
                    TRIAL_FUEL, TRIAL_FAULT, TRIAL_IO, TRIAL_REKEY };
void trial_check(enum trial_result reason);
int waiting(void);
void local_pause(void);
void local_key(u8 c);
void console_byte(u8 c);
int keyboard_step(void);
extern u8 audio_root[17];
extern u32 drawing[2 * 8192 + 1], drawing_size;
extern u32 audio_enabled;
void audio_prepare(u8 *secret);
int audio_step(int play);
void audio_stop(void);
void rekey(void);
void key_qr(const u8 *key, u8 modules[25][25]);
void authenticated(u32 next);
void show_auth(u32 next);
extern u32 local_only;
u32 dimensions(void);
void span(u32 xy, u32 color, u32 length);
u32 radio_identity(u32 function, u32 reg);
void phase(const char *name, u32 detail);
void plot(u32 offset, u32 color);
extern u32 usb_product, hci_length;
/* Optional authenticated SYNC offset 1. Only fixed public fields, never
 * user data, pointers, keys or arbitrary register addresses. */
extern struct diagnostics {
    u32 version;
    u8 source[16], phase[16];
    u32 pci[2][3], product, buffers, firmware, retries, connections, faults, fault_pc;
    u32 trial, last_trial;
    u8 program[32];
} health;
_Static_assert(sizeof(struct diagnostics) == 128, "Diagnostic wire layout changed");
/* Cached public capability registers. Never read the controller from stop(). */
extern struct usb_caps {
    u32 hcs1, hcs2, pages, count;
} usb_caps;
void usb_init(void);
void usb_control(const u8 *packet, u32 n);
void usb_send(const u8 *packet, u32 n);
u32 usb_receive(u32 ep, u8 *packet);
void radio_loop(void);
void seed_init(const u8 *secret);
#define BLOCK 128
#define UPLOAD 512
#define REQUEST (7 + UPLOAD + 16)
#define RESPONSE (32 + BLOCK + 16)
_Static_assert(REQUEST >= RESPONSE, "Signing buffer must fit replies");
u32 exchange(const u8 *request, u32 n, u8 *reply);
void sha256(const u8 *data, u32 length, u8 *digest);
void sign_packet(const u8 *key, const u8 *data, u32 length, u8 *tag);
#endif
