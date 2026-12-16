/* An opt-in PC speaker frame on PIT channel 2. The first eight notes
 * synchronize the receiver. The next forty carry a random challenge and
 * a short check. Neither the long-term nor the session key is played. */
#include "seed.h"

u8 audio_root[17];
u32 audio_enabled;
static u8 frame[26] = {0x0f, 0x4b, 0x1e, 0x69, [24] = 0x95, 0x20};
static u64 start;
static u32 note;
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
    if (play && !start && audio_enabled) {
        u8 state = speaker();
        if (state & 2) return 0;
        gate = state & 1;
        start = ticks();
        note = ~0u;
    }
    if (!start) return 0;
    u64 i = (ticks() - start) / ms(80);
    if (i >= 52) {
        audio_stop();
        return -1;
    }
    if (i == note) return 0;
    int first = note == ~0u;
    note = i;
    u32 symbol = (frame[i / 2] >> (i % 2 ? 0 : 4)) & 15;
    u32 divisor = 1193182 / (1000 + 100 * symbol);
    output(0x43, 0xb6);
    output(0x42, divisor);
    output(0x42, divisor >> 8);
    if (first) output(0x61, speaker() | 3);
    return first;
}
