#include "i_sound.h"
#include "rv64gc_config.h"
#include <stdint.h>

/* Bounded PCM producer for media-v1. Effects and music deliberately share the
 * same explicit ring; a hardware/operator synthesizer can replace this file. */
static snddevice_t devices[] = { SNDDEVICE_SB, SNDDEVICE_PCSPEAKER };
static int tone_phase;
static int tone_active;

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
static boolean init_sound(boolean prefix) { (void)prefix; return true; }
static void shutdown_sound(void) { tone_active = 0; }
static int get_lump(sfxinfo_t *s) { return s->lumpnum; }
static void update_params(int c, int v, int s) { (void)c; (void)v; (void)s; }
static int start_sound(sfxinfo_t *s, int c, int v, int p)
{ (void)s; (void)c; (void)v; (void)p; tone_active = 1; tone_phase = 0; return 0; }
static void stop_sound(int c) { (void)c; tone_active = 0; }
static boolean playing(int c) { (void)c; return tone_active; }
static void cache_sounds(sfxinfo_t *s, int n) { (void)s; (void)n; }
static void update_sound(void)
{
    if (!tone_active) return;
    for (int i = 0; i < 128; ++i) {
        int16_t v = (tone_phase++ & 32) ? 1800 : -1800;
        sample(v, v);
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

static boolean music_init(void) { return true; }
static void music_shutdown(void) { }
static void music_volume(int v) { (void)v; }
static void music_pause(void) { }
static void music_resume(void) { }
static void *music_register(void *d, int n) { (void)n; return d; }
static void music_unregister(void *h) { (void)h; }
static void music_play(void *h, boolean loop) { (void)h; (void)loop; tone_active = 1; }
static void music_stop(void) { tone_active = 0; }
static boolean music_playing(void) { return tone_active; }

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
