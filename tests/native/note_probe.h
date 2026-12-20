/* Stand in for the two extracted generation 6 hardware routines when
 * testing the generation 16 startup path. No I/O, controller or USB. */
#include <assert.h>
extern u32 wrong_product, wake_error, reset_error, wake, reset;

static void probe(u32 bus,u32 profile) {
    assert(bus==1 && profile==1 && api && !bar);
    put(descriptor,30);
    put(descriptor+10,64);
    put(descriptor+16,0x22);
    put(descriptor+18,0x23);
    put(descriptor+20,0x06cb);
    put(descriptor+22,wrong_product ? 0 : 0xcd41);
    pad.ready=1;
}

static int transfer(u32 command,u32 writes,u8 *out,u32 reads) {
    assert(writes==4 && out==input && !reads);
    if (!wake) {
        assert(command==0x08000022);
        wake++;
        if (wake_error) fail(wake_error);
    } else {
        assert(command==0x01000022 && !reset);
        reset++;
        if (reset_error) fail(reset_error);
    }
    return !(reset ? reset_error : wake_error);
}
