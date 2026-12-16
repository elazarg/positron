/* Straight-line unsigned functions of RCX. Every token expands to one fixed
 * instruction sequence. Literals can occupy only a push imm8 operand.
 * At most 24 pushes, no control transfers until the final return. */
#include "program.h"

int compile_program(struct program *resident, const u8 *digits, u32 count) {
    if (!count || count > MAX_TOKENS) return 0;
    static const struct {
        u8 consume, produce, size, bytes[16];
    } ops[] = {
        {0,1,1,{0x51}},                           /* x: push rcx */
        {1,2,3,{0x58,0x50,0x50}},                 /* dup */
        {2,1,7,{0x5a,0x58,0x48,0x0f,0xaf,0xc2,0x50}}, /* mul */
        {2,1,6,{0x5a,0x58,0x48,0x01,0xd0,0x50}},  /* add */
        {2,1,6,{0x5a,0x58,0x48,0x29,0xd0,0x50}},  /* sub */
        {2,1,6,{0x5a,0x58,0x48,0x31,0xd0,0x50}},  /* xor */
        {2,1,6,{0x5a,0x58,0x48,0x21,0xd0,0x50}},  /* and */
        {2,1,6,{0x5a,0x58,0x48,0x09,0xd0,0x50}},  /* or */
        {2,1,12,{0x5a,0x58,0x48,0x39,0xd0,0x0f,0x92,0xc0,0x0f,0xb6,0xc0,0x50}}, /* lt */
        {3,1,12,{0x5a,0x58,0x41,0x58,0x4d,0x85,0xc0,0x48,0x0f,0x44,0xc2,0x50}}, /* if */
        {2,1,12,{0x5a,0x58,0x48,0x39,0xd0,0x0f,0x94,0xc0,0x0f,0xb6,0xc0,0x50}}, /* eq */
    };
    u8 tokens[MAX_TOKENS], code[sizeof(resident->code)];
    u32 depth = 0, size = 0;
    for (u32 i = 0; i < count; ++i) {
        if (digits[2*i] > 9 || digits[2*i+1] > 9) return 0;
        u32 t = digits[2*i]*10 + digits[2*i+1];
        tokens[i] = t;
        if (t < 80) {
            code[size++] = 0x6a;
            code[size++] = t;
            ++depth;
        } else {
            t -= 80;
            if (t >= sizeof(ops)/sizeof(*ops) || depth < ops[t].consume ||
                ops[t].size > sizeof(ops[t].bytes)) return 0;
            depth = depth - ops[t].consume + ops[t].produce;
            for (u32 j = 0; j < ops[t].size; ++j) code[size++] = ops[t].bytes[j];
        }
    }
    if (depth != 1) return 0;
    code[size++] = 0x58; /* pop rax, restoring the exact entry stack */
    code[size++] = 0xcd;
    code[size++] = 0x80;
    for (u32 i = 0; i < count; ++i) resident->tokens[i] = tokens[i];
    for (u32 i = 0; i < size; ++i) resident->code[i] = code[i];
    resident->count = count;
    resident->size = size;
    return 1;
}
