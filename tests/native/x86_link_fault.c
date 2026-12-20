/* Frame classification only. No exceptions or privileged code run here. */
#include <assert.h>
#include "../../gate/x86/link_fault.h"

int main(void) {
    struct trap t = {0, 0, USER_CODE + 3, 0x1b, 0x10046, USER_TOP - 8, 0x23};
    assert(user_error(&t, 8, 5) == LINK_DIVIDE);
    assert(!user_error(&t, 1, 5));  /* Only RUN can have operands pushed. */
    t.sp = USER_TOP;
    for (u32 op = 1; op <= 3; ++op)
        assert(user_error(&t, op, 11) == LINK_DIVIDE);
    for (u32 op = 4; op < 8; ++op)
        assert(!user_error(&t, op, 5));
    t.vector = 6;
    t.ip = USER_CODE;
    t.flags = 2;
    assert(user_error(&t, 8, 2) == LINK_INVALID);
    assert(!user_error(&t, 8, 0));
    assert(!user_error(&t, 8, PAGE+1));
    for (u32 n = 0; n < 256; ++n) {
        t.vector = n;
        assert(!!user_error(&t, 8, 2) == (n == 0 || n == 6));
    }
    t.vector = 6;
    t.cs = 8;
    assert(!user_error(&t, 8, 2));
    t.cs = 0x1b;
    t.ss = 0x10;
    assert(!user_error(&t, 8, 2));
    t.ss = 0x23;
    t.error = 1;
    assert(!user_error(&t, 8, 2));
    t.error = 0;
    t.flags = 0x202;
    assert(!user_error(&t, 8, 2));
    t.flags = 0;
    assert(!user_error(&t, 8, 2));
    t.flags = 2;
    t.ip = USER_CODE - 1;
    assert(!user_error(&t, 8, 2));
    t.ip = USER_CODE + 2;
    assert(!user_error(&t, 8, 2));
    t.ip = USER_CODE;
    t.sp = USER_TOP - 8 * MAX_TOKENS;
    assert(user_error(&t, 8, 2) == LINK_INVALID);
    t.sp -= 8;
    assert(!user_error(&t, 8, 2));
    t.sp = USER_TOP + 8;
    assert(!user_error(&t, 8, 2));
    t.sp = USER_TOP - 1;
    assert(!user_error(&t, 8, 2));
}
