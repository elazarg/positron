#ifndef POSITRON_X86_PROGRAM_H
#define POSITRON_X86_PROGRAM_H
#include "boot.h"

#define MAX_TOKENS 24
#define MAX_DIGITS (8 + MAX_TOKENS*2)
struct program {
    u32 count, size;
    u8 tokens[MAX_TOKENS];
    u8 code[16*MAX_TOKENS + 3];
};

/* A failed compilation leaves the resident program untouched. */
int compile_program(struct program *resident, const u8 *digits, u32 count);
#endif
