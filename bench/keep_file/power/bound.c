#include "../file.c"

void sha256(const u8 *, u32, u8 *);
void reviewed_file(u8 *digest) { sha256(expected, SIZE, digest); }
void retire_store(void) { live = 0; }
