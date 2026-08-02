#include "doomkeys.h"
#include "m_argv.h"
#include "doomgeneric.h"

#include <stdio.h>
#include <unistd.h>
#include <ctype.h>

#include <stdbool.h>
#include "rv64gc_config.h"

#if LINUX_TARGET
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/select.h>
#include <termios.h>

static struct termios old_term;
#endif

#define TARGET_RESX 320
#define TARGET_RESY 200
#define TARGET_CHANNELS 1

int DOOMGENERIC_RESX;
int DOOMGENERIC_RESY;
int DOOMGENERIC_CHANNELS;
volatile unsigned char *DOOMGENERIC_FB;

static int old_resx;
static int old_resy;

static volatile unsigned char *fb_dimensions;
static volatile unsigned char *fb_channels;
static volatile unsigned char *term_dimensions;
static volatile unsigned char *fb_render;
static volatile unsigned char *uart_read;
static volatile unsigned char *input_ring = (volatile unsigned char *)0x81800000;
static uint64_t frame_sequence;

static int term_cols;
static int term_rows;


void get_fb_info()
{
  uint32_t resolution = *(uint32_t *)fb_dimensions;

  DOOMGENERIC_RESX = resolution & 0xffff;
  DOOMGENERIC_RESY = (resolution >> 16) & 0xffff;
  DOOMGENERIC_CHANNELS = *fb_channels;
}

void set_terminal_resolution(uint64_t cols, uint64_t rows)
{
  *(uint32_t *)term_dimensions = (rows << 16) | cols;
}

void get_terminal_resolution(void)
{
  uint32_t dimensions = *(uint32_t *)term_dimensions;
  term_cols = dimensions & 0xffff;
  term_rows = (dimensions >> 16) & 0xffff;
}

void set_resolution(uint64_t width, uint64_t height)
{
  *(uint32_t *)fb_dimensions = (height << 16) | width;
}

#if LINUX_TARGET
void cleanup(void)
{
  tcsetattr(0, TCSAFLUSH, &old_term);
  set_resolution(old_resx, old_resy);
  set_terminal_resolution(term_cols, term_rows);
}
#endif

void DG_Init()
{
#if LINUX_TARGET
  int fd = open("/dev/mem", O_RDWR | O_SYNC);
  if (fd < 0) {
    perror("Failed to open /dev/mem");
    exit(1);
  }

  fb_render = mmap(NULL, 5 * sizeof(uint32_t) + TARGET_RESX * TARGET_RESY * TARGET_CHANNELS, PROT_READ | PROT_WRITE, MAP_SHARED, fd, fb_render_addr);
  if (fb_dimensions == MAP_FAILED) {
    perror("Failed to mmap fb_dimensions");
    exit(1);
  }

  uart_read = mmap(NULL, 1, PROT_READ | PROT_WRITE, MAP_SHARED, fd, uart_read_addr);
  if (fb_dimensions == MAP_FAILED) {
    perror("Failed to mmap uart_read");
    exit(1);
  }

  fb_dimensions = fb_render + 1 * sizeof(uint32_t);
  term_dimensions = fb_render + 2 * sizeof(uint32_t);
  fb_channels = fb_render + 3 * sizeof(uint32_t);
  DOOMGENERIC_FB = fb_render + 4 * sizeof(uint32_t);

  close(fd);

  struct termios term;
  tcgetattr(0, &term);
  tcgetattr(0, &old_term);
  term.c_lflag &= ~(ECHO | ICANON);
  tcsetattr(0, TCSAFLUSH, &term);

  get_fb_info();

  old_resx = DOOMGENERIC_RESX;
  old_resy = DOOMGENERIC_RESY;

  get_terminal_resolution();

  atexit(cleanup);
  at_quick_exit(cleanup);
#else
  fb_dimensions = fb_dimensions_addr;
  fb_channels = fb_channels_addr;
  term_dimensions = term_dimensions_addr;
  fb_render = fb_render_addr;
  uart_read = uart_read_addr;
  DOOMGENERIC_FB = framebuffer_start_addr;
#endif

  set_resolution(TARGET_RESX, TARGET_RESY);
  get_fb_info();
  set_terminal_resolution(40, 16);
  frame_sequence = 0;
  DOOMGENERIC_FB = framebuffer_start_addr;
}

void DG_DrawFrame()
{
  /* Publish only after Doom has finished writing the complete slot. */
  frame_sequence++;
  *(volatile uint64_t *)fb_sequence_addr = frame_sequence;
  DOOMGENERIC_FB = framebuffer_start_addr
      + ((frame_sequence & 1) ? 64000 : 0);
}

void DG_SleepMs(uint32_t ms)
{
  uint32_t start = DG_GetTicksMs();

  while (DG_GetTicksMs() < start + ms)
  {
  }
}

uint32_t DG_GetTicksMs()
{
  /* S-mode cargo cannot assume scounteren; the operator wires the CLINT
   * monotonic counter as ordinary read-only MMIO instead.
   *
   * The counter is not in kHz. The world's device tree reports
   * timebase-frequency = 10,000,000, so a millisecond is ten thousand ticks.
   * Dividing by a thousand made this clock run ten times fast, which is not
   * an obviously broken clock — it is a game that plays at ten times speed,
   * because DG_SleepMs and Doom's tic counter are both derived from it. */
  volatile uint64_t *mtime = (volatile uint64_t *)0x0200bff8ULL;
  return (uint32_t)(*mtime / (CLINT_TICKS_PER_SECOND / 1000));
}

typedef struct
{
  char host_key;
  int doom_key;
  int state;
  uint32_t deadline;
} key;

/* How long a key stays down after the last byte for it.
 *
 * A terminal delivers presses only: there is no release byte to read. The
 * rule used to be "a key stays down until a *different* key arrives", and
 * that is unplayable — one tap of A turns you through 360 degrees and one tap
 * of space empties the magazine, because nothing ever releases the key. It
 * also allowed exactly one key at a time, so moving cancelled firing.
 *
 * Each key now expires on its own, and the terminal's auto-repeat refreshes
 * the deadline while you hold it. Tap for a short press, hold for a
 * continuous one, and several keys can be down at once. This has to comfortably
 * exceed the auto-repeat interval (tens of milliseconds) without leaving a tap
 * hanging; the initial repeat delay is longer than this, so a hold presses,
 * briefly releases, then stays down. */
#define KEY_HOLD_MS 200

key keys[] = {
    {.host_key = 'W',
     .doom_key = KEY_UPARROW},

    {.host_key = 'A',
     .doom_key = KEY_LEFTARROW},

    {.host_key = 'S',
     .doom_key = KEY_DOWNARROW},

    {.host_key = 'D',
     .doom_key = KEY_RIGHTARROW},

    {.host_key = 'O',
     .doom_key = KEY_ENTER},

    {.host_key = ' ',
     .doom_key = KEY_FIRE},

    {.host_key = 'E',
     .doom_key = KEY_USE},

    {.host_key = 'Q',
     .doom_key = KEY_ESCAPE},

    {.host_key = 'Y',
     .doom_key = 'y'},

    {.host_key = 'N',
     .doom_key = 'n'},

    {.host_key = 'P'},
};
const int keys_size = sizeof(keys) / sizeof(keys[0]);

int speed_toggle = 0;

int DG_GetKey(int *pressed, unsigned char *doomKey)
{
  uint32_t now = DG_GetTicksMs();

  uint64_t consumer = *(volatile uint64_t *)(input_ring + 24);
  uint64_t producer = *(volatile uint64_t *)(input_ring + 16);
  if (consumer != producer)
  {
    char c = *(volatile unsigned char *)(input_ring + 64 + (consumer & 4095));
    *(volatile uint64_t *)(input_ring + 24) = consumer + 1;
    c = toupper(c);

    for (int i = 0; i < keys_size; i++)
    {
      if (keys[i].host_key != c) continue;
      keys[i].deadline = now + KEY_HOLD_MS;
      if (c == 'P')
      {
        /* Run/walk, read by g_game.c. A held P must toggle once, not once
         * per auto-repeat, so this is edge-triggered on the way down. */
        if (keys[i].state == 0)
        {
          keys[i].state = 1;
          speed_toggle = !speed_toggle;
        }
        return 0;
      }
      if (keys[i].state == 0)
      {
        keys[i].state = 1;
        *doomKey = keys[i].doom_key;
        *pressed = 1;
        return 1;
      }
      return 0;   /* already down: this is auto-repeat, nothing new to say */
    }
    return 0;     /* not a key this port maps */
  }

  /* Nothing waiting to be read, so release whatever has gone quiet. Signed
   * difference, so a wrapped 32-bit millisecond counter still compares. */
  for (int i = 0; i < keys_size; i++)
  {
    if (keys[i].state == 0) continue;
    if ((int32_t)(now - keys[i].deadline) < 0) continue;
    keys[i].state = 0;
    if (keys[i].host_key == 'P') return 0;
    *doomKey = keys[i].doom_key;
    *pressed = 0;
    return 1;
  }

  return 0;
}

void DG_SetWindowTitle(const char *title)
{
}
