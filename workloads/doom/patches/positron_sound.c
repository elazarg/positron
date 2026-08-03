/* SPDX-License-Identifier: GPL-2.0-or-later
 * Copyright (c) 2026 Elazar Gershuni
 *
 * Bounded PCM producer for the POSITRON media rings.
 *
 * Unlike ../port/positron_sys.c, this file is GPL and has to be: it includes
 * i_sound.h, w_wad.h and z_zone.h, implements Doom's own sound interface, and
 * mixes lumps read through Doom's WAD reader. That makes it a derivative work
 * of the engine, so it carries the engine's terms — GPLv2-or-later, matching
 * the headers it uses. The binary as a whole is GPLv3, because the vendored
 * upstream repository is. See ../README.md.
 */
#include "i_sound.h"
#include "rv64gc_config.h"
#include "w_wad.h"
#include "z_zone.h"
#include <stdint.h>

/* Bounded PCM producer for media, mixing the operator's own sound lumps.
 *
 * Everything above this file is stock Doom and was already working: s_sound.c
 * picks a channel, computes a volume from the listener's distance and a
 * separation from the angle, and calls StartSound. This file used to throw all
 * of that away and toggle a 689 Hz square wave, which is why the game beeped
 * in time with events it was otherwise handling correctly.
 *
 * What it does now is what i_sdlsound.c does, minus SDL: read the DMX lump out
 * of the WAD the world mapped for us, step through it at the ratio between its
 * rate and ours, scale by the volume and separation Doom already worked out,
 * sum the active channels, and write the result into the media ring. There
 * is no audio device here and no host involvement: the ring is the contract,
 * and a replaceable host reflex is what eventually makes it audible.
 *
 * Mixing happens on the machine because the ring carries PCM, not events. That
 * is the same split as the frame ring, which carries pixels rather than a
 * display list, and it keeps the operator's side free to be anything that can
 * consume 44.1 kHz stereo.
 */

static snddevice_t devices[] = { SNDDEVICE_SB, SNDDEVICE_PCSPEAKER };

/* DMX lumps are 8-bit unsigned, usually 11025 Hz, with an 8-byte header and
 * 16 pad bytes at each end that DMX itself skipped. */
#define DMX_HEADER 8
#define DMX_PAD 16

#define MIX_CHANNELS 16

/* Mix whatever the ring will take, not a fixed slice.
 *
 * The stub wrote 128 frames per call, which was fine for a continuous tone
 * nobody was timing. For real audio it is a rate: 128 frames at Doom's ~70
 * calls a second is under 9,000 frames a second against the 44,100 the
 * consumer drains, so every effect played about four times too slowly and the
 * ring ran dry between them -- one sound, stretched, with gaps.
 *
 * The rate a fixed slice implies is only correct if the call rate is known,
 * and it is not: it varies with the frame rate. So top the ring up instead and
 * let `room()` decide. That is self-regulating at exactly the consumer's rate,
 * whatever the caller does. The cap is only there to bound one call's work. */
#define MIX_BLOCK 4096

typedef struct
{
    const uint8_t *samples;   /* into the WAD, which is immutable and mapped */
    uint32_t length;          /* samples, after the padding is removed */
    uint32_t position;        /* 16.16 fixed-point cursor into `samples` */
    uint32_t step;            /* 16.16 increment: source rate over ours */
    int left;                 /* volume already folded with panning */
    int right;
    int active;
} mix_channel_t;

static mix_channel_t channels[MIX_CHANNELS];

/* Audio is the one thing here with an external clock. Real hardware consumes
 * at exactly 44,100 frames a second, and that is what sets the pitch; nothing
 * in this path does. Mixing a fixed slice per call ran slow, because the call
 * rate is lower than the frame rate. Mixing whatever the ring would take ran
 * *fast*, because the ring is drained by a loop with no clock in it either --
 * 159 seconds of sound came out of a 55 second run.
 *
 * So take the rate from the machine's own monotonic counter and mix exactly
 * the frames that have come due. Anything the ring cannot hold is dropped,
 * which media allows and which is the honest response to a consumer that
 * has stopped: drop the audio, never stall the game. */
extern uint32_t DG_GetTicksMs(void);
static uint32_t mixed_to_ms;

static uint64_t producer(void) { return *(volatile uint64_t *)(audio_ring_addr + 40); }
static uint64_t consumer(void) { return *(volatile uint64_t *)(audio_ring_addr + 48); }

static void sample(int16_t left, int16_t right)
{
    uint64_t cap = *(volatile uint64_t *)(audio_ring_addr + 32);
    uint64_t p = producer();
    if (p - consumer() + 4 > cap) return;
    volatile uint8_t *d = audio_ring_addr + 64 + (p % cap);
    d[0] = (uint8_t)left; d[1] = (uint8_t)(left >> 8);
    d[2] = (uint8_t)right; d[3] = (uint8_t)(right >> 8);
    *(volatile uint64_t *)(audio_ring_addr + 40) = p + 4;
}

/* How much room is left before the consumer would be overrun. media says a
 * stalled consumer may drop media but may not stop the producer, so this only
 * ever limits how much is mixed -- it never blocks the game. */
static uint64_t room(void)
{
    uint64_t cap = *(volatile uint64_t *)(audio_ring_addr + 32);
    uint64_t pending = producer() - consumer();
    return pending >= cap ? 0 : (cap - pending) / 4;
}

/* Doom prefixes its sfx lump names with "ds"; Heretic and Hexen do not. The
 * engine tells the module which at init and nowhere else, so keep it. */
static boolean sfx_prefix = true;

static boolean init_sound(boolean prefix)
{
    sfx_prefix = prefix;
    for (int i = 0; i < MIX_CHANNELS; ++i) channels[i].active = 0;
    return true;
}

static void shutdown_sound(void)
{
    for (int i = 0; i < MIX_CHANNELS; ++i) channels[i].active = 0;
}

/* Resolve the sfx to a WAD lump. The caller assigns this to sfxinfo->lumpnum,
 * so returning that field is circular -- the lump never gets looked up, every
 * start_sound is rejected, and the result is silence. The stub could return it
 * because the stub never used it. */
static int get_lump(sfxinfo_t *sfx)
{
    char name[16];
    const char *source = (sfx->link != NULL ? sfx->link : sfx)->name;
    int i = 0;
    if (sfx_prefix) { name[i++] = 'd'; name[i++] = 's'; }
    while (*source && i < (int)sizeof(name) - 1) name[i++] = *source++;
    name[i] = '\0';
    return W_CheckNumForName(name);
}

/* Doom hands us a volume in 0..127 and a separation in 0..254, where 127 is
 * centred. Fold them into one gain per side so the mixing loop stays a
 * multiply-accumulate. */
static void set_gain(mix_channel_t *channel, int volume, int separation)
{
    if (volume < 0) volume = 0;
    if (volume > 127) volume = 127;
    if (separation < 0) separation = 0;
    if (separation > 254) separation = 254;
    channel->left = (volume * (254 - separation)) / 254;
    channel->right = (volume * separation) / 254;
}

static void update_params(int c, int volume, int separation)
{
    if (c < 0 || c >= MIX_CHANNELS || !channels[c].active) return;
    set_gain(&channels[c], volume, separation);
}

static int start_sound(sfxinfo_t *sfx, int c, int volume, int separation)
{
    if (c < 0 || c >= MIX_CHANNELS || sfx == NULL || sfx->lumpnum < 0) return -1;

    const uint8_t *data = (const uint8_t *)W_CacheLumpNum(sfx->lumpnum, PU_STATIC);
    unsigned int lumplen = (unsigned int)W_LumpLength(sfx->lumpnum);
    /* Reject anything that is not a DMX effect rather than playing noise. */
    if (data == NULL || lumplen < DMX_HEADER || data[0] != 0x03 || data[1] != 0x00)
        return -1;

    unsigned int rate = (unsigned int)((data[3] << 8) | data[2]);
    unsigned int length = (unsigned int)((data[7] << 24) | (data[6] << 16)
                                         | (data[5] << 8) | data[4]);
    if (rate == 0 || length > lumplen - DMX_HEADER) return -1;
    /* DMX ignored the pad bytes at both ends; keeping them adds a click. */
    const uint8_t *samples = data + DMX_HEADER;
    if (length > 2 * DMX_PAD) { samples += DMX_PAD; length -= 2 * DMX_PAD; }
    if (length < 8) return -1;

    mix_channel_t *channel = &channels[c];
    channel->samples = samples;
    channel->length = length;
    channel->position = 0;
    /* 16.16, so an 11025 Hz lump advances a quarter sample per output frame. */
    channel->step = (uint32_t)(((uint64_t)rate << 16) / (uint64_t)snd_samplerate);
    set_gain(channel, volume, separation);
    channel->active = 1;
    return c;
}

static void stop_sound(int c)
{
    if (c >= 0 && c < MIX_CHANNELS) channels[c].active = 0;
}

static boolean playing(int c)
{
    return c >= 0 && c < MIX_CHANNELS && channels[c].active;
}

static void cache_sounds(sfxinfo_t *s, int n) { (void)s; (void)n; }

static void update_sound(void)
{
    int playing_any = 0;
    for (int i = 0; i < MIX_CHANNELS; ++i) playing_any |= channels[i].active;
    if (!playing_any) { mixed_to_ms = DG_GetTicksMs(); return; }

    uint32_t now = DG_GetTicksMs();
    if (mixed_to_ms == 0) { mixed_to_ms = now; return; }
    uint32_t elapsed = now - mixed_to_ms;
    if (elapsed == 0) return;
    /* Never try to make up more than a moment: a long stall is silence that
     * already happened, not a debt to repay at the wrong pitch. */
    if (elapsed > 250) elapsed = 250;
    mixed_to_ms = now;

    uint64_t due = ((uint64_t)elapsed * (uint64_t)snd_samplerate) / 1000;
    uint64_t available = room();
    if (available > due) available = due;
    if (available > MIX_BLOCK) available = MIX_BLOCK;

    for (uint64_t frame = 0; frame < available; ++frame)
    {
        int left = 0;
        int right = 0;
        for (int i = 0; i < MIX_CHANNELS; ++i)
        {
            mix_channel_t *channel = &channels[i];
            if (!channel->active) continue;
            uint32_t index = channel->position >> 16;
            if (index >= channel->length) { channel->active = 0; continue; }
            /* DMX samples are unsigned with silence at 128. */
            int value = (int)channel->samples[index] - 128;
            left += value * channel->left;
            right += value * channel->right;
            channel->position += channel->step;
        }
        /* Clamp rather than wrap: a wrapped mix is a loud click, and several
         * loud effects at once is exactly when it would happen. */
        if (left > 32767) left = 32767; else if (left < -32768) left = -32768;
        if (right > 32767) right = 32767; else if (right < -32768) right = -32768;
        sample((int16_t)left, (int16_t)right);
    }
}

sound_module_t positron_sound = {
    devices, 2, init_sound, shutdown_sound, get_lump, update_sound,
    update_params, start_sound, stop_sound, playing, cache_sounds
};
sound_module_t DG_sound_module = {
    devices, 2, init_sound, shutdown_sound, get_lump, update_sound,
    update_params, start_sound, stop_sound, playing, cache_sounds
};

/* Music stays silent. The MUS data and mus2mid.c are both present, but a MIDI
 * stream needs a synthesizer -- instrument voices, envelopes, a mixer of its
 * own -- and that is a second piece of work rather than a variation on this
 * one. Silence is the honest placeholder; the beep it replaces was never
 * music either. */
static boolean music_init(void) { return true; }
static void music_shutdown(void) { }
static void music_volume(int v) { (void)v; }
static void music_pause(void) { }
static void music_resume(void) { }
static void *music_register(void *d, int n) { (void)n; return d; }
static void music_unregister(void *h) { (void)h; }
static void music_play(void *h, boolean loop) { (void)h; (void)loop; }
static void music_stop(void) { }
static boolean music_playing(void) { return false; }

music_module_t positron_music = {
    devices, 2, music_init, music_shutdown, music_volume, music_pause,
    music_resume, music_register, music_unregister, music_play, music_stop,
    music_playing, update_sound
};
music_module_t DG_music_module = {
    devices, 2, music_init, music_shutdown, music_volume, music_pause,
    music_resume, music_register, music_unregister, music_play, music_stop,
    music_playing, update_sound
};
