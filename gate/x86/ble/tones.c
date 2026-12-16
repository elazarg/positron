/* Provisioned PC speaker pairing on PIT channel 2. Both modes play the same
 * public challenge and check. F3 encodes two bits per 40 ms note,
 * F4 encodes four bits per 80 ms note. No secret is played. */
#include "seed.h"

u8 audio_root[17];
u32 audio_enabled;
static u8 frame[26] = {0x0f, 0x4b, 0x1e, 0x69, [24] = 0x95, 0x20};
static u64 start, next_frame;
static u32 note;
static int mode;
static u8 gate;

void audio_prepare(u8 *secret) {
    if (!audio_enabled) return;
    u8 message[21] = {'P', 'O', 'S', '1', 1}, check[16];
    copy(message + 5, secret, 16);
    copy(frame + 4, secret, 16);
    sign_packet(audio_root, message, sizeof(message), secret);
    message[4] = 2;
    sign_packet(audio_root, message, sizeof(message), check);
    copy(frame + 20, check, 4);
    next_frame = ticks() + ms(2000);
}

static u8 speaker(void) {
    u8 value;
    __asm__ volatile("inb $0x61,%0" : "=a"(value));
    return value;
}

static void output(u16 port, u8 value) {
    __asm__ volatile("outb %0,%1" : : "a"(value), "Nd"(port));
}

void audio_stop(void) {
    if (start) output(0x61, (speaker() & ~3) | gate);
    start = 0;
}

/* Poll from the normal key loop. Never wait for a note to finish. */
int audio_step(int play) {
    /* Called only while pairing is visible. Manual mode changes take priority. */
    if (play && start && play != mode) audio_stop();
    if (!start && !play && ticks() >= next_frame) play = 1;
    if (play && !start && audio_enabled) {
        next_frame = ticks() + ms(12000);
        u8 state = speaker();
        if (state & 2) return 0;
        gate = state & 1;
        mode = play;
        start = ticks();
        note = ~0u;
    }
    if (!start) return 0;
    u32 bits = mode == 2 ? 4 : 2, per_byte = 8 / bits;
    u64 i = (ticks() - start) / ms(20 * bits);
    if (i >= sizeof(frame) * per_byte) {
        audio_stop();
        return -1;
    }
    if (i == note) return 0;
    int first = note == ~0u;
    note = i;
    u32 shift = 8 - bits * (1 + i % per_byte);
    u32 symbol = (frame[i / per_byte] >> shift) & ((1u << bits) - 1);
    /* Native PIT divisors 59..56 select 20.22..21.31 kHz. */
    u32 divisor = mode == 2 ? 1193182 / (1000 + 100 * symbol) : 59 - symbol;
    /* F3 programs mode 3 once. A new divisor takes effect at a half-cycle
     * boundary. F5 retains the original per-note restart for comparison. */
    if (first || mode != 1) output(0x43, 0xb6);
    output(0x42, divisor);
    output(0x42, divisor >> 8);
    if (first) output(0x61, speaker() | 3);
    return first ? mode : 0;
}
