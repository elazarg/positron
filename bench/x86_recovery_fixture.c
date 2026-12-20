/* Guest-only fixture appended to a private copy of the normal compiler.
 * Accept exactly the same programs. Replace two single-literal bodies
 * after validation so ordinary user errors can reach the real IDT. */
#undef compile_program
int compile_program(struct program *resident, const u8 *digits, u32 count) {
    if (!compile_checked(resident, digits, count)) return 0;
    if (count == 1 && resident->tokens[0] == 1) {
        /* push rcx, xor edx, edx, div edx. One operand remains on the stack. */
        const u8 divide[] = {0x51, 0x31, 0xd2, 0xf7, 0xf2};
        resident->size = sizeof(divide);
        for (u32 i = 0; i < sizeof(divide); ++i) resident->code[i] = divide[i];
    } else if (count == 1 && resident->tokens[0] == 2) {
        resident->code[0] = 0x0f;   /* ud2 */
        resident->code[1] = 0x0b;
        resident->size = 2;
    }
    return 1;
}
