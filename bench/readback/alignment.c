/* The adapter can use a declaration to limit possible read alignments. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>

int main(void) {
    unsigned memory = 0, length = 0;
#ifdef STATX_DIOALIGN
    struct statx s = {0};
    unsigned request = STATX_DIOALIGN;
#ifdef STATX_DIO_READ_ALIGN
    request |= STATX_DIO_READ_ALIGN;
#endif
    if (statx(0, "", AT_EMPTY_PATH, request, &s) == 0 && (s.stx_mask & STATX_DIOALIGN)) {
        memory = s.stx_dio_mem_align;
        length = s.stx_dio_offset_align;
#ifdef STATX_DIO_READ_ALIGN
        if ((s.stx_mask & STATX_DIO_READ_ALIGN) && s.stx_dio_read_offset_align)
            length = s.stx_dio_read_offset_align;
#endif
    }
#endif
    printf("%u %u\n", memory, length);
}
