/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Elazar Gershuni
 *
 * Where this world puts the media rings, and how fast its clock runs.
 *
 * These are addresses and offsets, not engine code: nothing here derives from
 * Doom, which is why this file is MIT while everything it is compiled beside is
 * GPL. The patch in ../patches/ makes the vendored `rv64gc_config.h` include it
 * instead of naming the emulator's own framebuffer.
 *
 * The offsets are the contract in protocols/media.md, and three implementations
 * have to agree on them: this producer, the `media-sink` recipe, and the host
 * reflex in harness/physical_media.py. tests/test_media_presentation.py reads
 * this file and that document and fails when they disagree — a wrong offset
 * costs nothing until a consumer trusts it, and then that consumer reads the
 * wrong address and gets no pixels while every producer reports success.
 */
#ifndef POSITRON_WORLD_H_
#define POSITRON_WORLD_H_

#include <stdint.h>

/* The frame ring. worlds/interactive/world.json places it; a port to another
 * machine changes these together with the manifest. */
#define fb_render_addr ((volatile unsigned char *)0x83c00000)
/* Private 32-bit packed dimensions. Leave the sink's two separate 64-bit
 * geometry words at 8 and 16 intact during producer initialization. */
#define fb_dimensions_addr (fb_render_addr + 64)
#define term_dimensions_addr (fb_render_addr + 68)
#define fb_channels_addr (fb_render_addr + 24)
#define fb_sequence_addr (fb_render_addr + 40)
#define fb_consumer_addr (fb_render_addr + 48)
#define framebuffer_start_addr (fb_render_addr + 128)

/* The audio ring, same shape and same rules. */
#define audio_ring_addr ((volatile unsigned char *)0x83d00000)

/* CLINT mtime rate for this world. `./positron hello --dtb` reports it as
 * /cpus timebase-frequency; QEMU virt is 10 MHz. A port to another machine
 * must change this with the addresses above. */
#define CLINT_TICKS_PER_SECOND 10000000ULL

#endif
