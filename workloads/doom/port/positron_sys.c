/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Elazar Gershuni
 *
 * Freestanding syscall and stdio stubs for the Doom cargo.
 *
 * This file includes no Doom header and derives from no Doom code — it exists
 * to satisfy picolibc on a machine with no operating system under it. It is
 * therefore MIT, and stays MIT even though it is linked into a GPL binary:
 * combining a permissive file into a GPL work makes the *work* GPL, not the
 * file. See ../README.md.
 */
#include <errno.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>

/* Compatibility block for the interactive world launcher. These are ordinary
 * application data, not a syscall ABI; the Doom platform does not inspect
 * them. */
__attribute__((used, section(".data.keep"))) uint64_t CONFIG[4];
__attribute__((used, section(".data.keep"))) uint64_t STATS[7] = { 1, 0, 0, 0, 0, 0, 0 };

volatile unsigned char *positron_uart = (volatile unsigned char *)0x10000000;
int _write(int fd, const char *data, int size)
{
    (void)fd;
    for (int i = 0; i < size; ++i) *positron_uart = (unsigned char)data[i];
    return size;
}
int _close(int fd) { (void)fd; return -1; }
int _read(int fd, void *buf, int size) { (void)fd; (void)buf; (void)size; return 0; }
long _lseek(int fd, long off, int whence) { (void)fd; (void)off; (void)whence; return -1; }
int _open(const char *path, int flags, int mode) { (void)path; (void)flags; (void)mode; errno = ENOENT; return -1; }
int _unlink(const char *path) { (void)path; return -1; }
int _rename(const char *a, const char *b) { (void)a; (void)b; return -1; }
int _fstat(int fd, void *st) { (void)fd; (void)st; return -1; }
int _isatty(int fd) { (void)fd; return 1; }
void _exit(int code) { (void)code; for (;;) { __asm__ volatile("wfi"); } }

/* picolibc's hosted stdio names these without newlib's underscore prefix. */
int open(const char *p, int f, int m) { return _open(p, f, m); }
int close(int f) { return _close(f); }
int read(int f, void *b, int n) { return _read(f, b, n); }
long lseek(int f, long o, int w) { return _lseek(f, o, w); }
int write(int f, const void *b, int n) { return _write(f, b, n); }
int unlink(const char *p) { return _unlink(p); }
int rename(const char *a, const char *b) { return _rename(a, b); }
void *__tls_base = 0;
#undef stdin
#undef stdout
#undef stderr
/* The gate owns the UART. Doom diagnostics stay local/quiet rather than
 * corrupting the operator protocol; a future console reflex can route them. */
static int stream_put(char c, FILE *f) { (void)c; (void)f; return 0; }
static int stream_get(FILE *f) { (void)f; return EOF; }
static int stream_flush(FILE *f) { (void)f; return 0; }
static FILE out_stream = { 0, __SWR, stream_put, stream_get, stream_flush };
static FILE in_stream = { 0, __SRD, stream_put, stream_get, stream_flush };
FILE *const stdin = &in_stream;
FILE *const stdout = &out_stream;
FILE *const stderr = &out_stream;
