#ifndef RVCONFIG_H_
#define RVCONFIG_H_
#include <stdint.h>

#define fb_render_addr ((volatile unsigned char *)0x81900000)
#define fb_dimensions_addr (fb_render_addr + 8)
#define term_dimensions_addr (fb_render_addr + 16)
#define fb_channels_addr (fb_render_addr + 24)
#define framebuffer_start_addr (fb_render_addr + 128)
#define fb_sequence_addr (fb_render_addr + 40)
#define fb_consumer_addr (fb_render_addr + 48)
#define audio_ring_addr ((volatile unsigned char *)0x81a00000)

#define uart_write_addr ((volatile unsigned char *)0x10000000)
#define uart_read_addr ((volatile unsigned char *)0x10000000)

#define syscon_addr ((volatile unsigned short *)0x11100000)
#define syscon_poweroff (0x5555)
#define syscon_reboot (0x7777)

#endif
