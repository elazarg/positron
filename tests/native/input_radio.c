/* Exercise both receive paths and the boundary between USB callbacks
 * and foreground code without opening any actual USB handle. */
#include <assert.h>
#include <setjmp.h>
#include <string.h>
#include "../../bench/input_radio/usb.c"

struct services *services;
struct companion observer;
static jmp_buf back;
_Noreturn void stop(u32 reason) {
    longjmp(back, reason);
}
void phase(const char *label, u32 detail) {
    (void)label;
    (void)detail;
}
static u8 desc[18] = {18, 1, 0, 2, 0xe0, 1, 1, 64, 0x87, 0x80, 0xaa, 0x0a};
static u8 face[9] = {9, 4, 0, 0, 3, 0xe0, 1, 1};
static u8 eps[3][7] = {{7, 5, 0x81, 3, 16, 0, 1}, {7, 5, 0x82, 2, 64}, {7, 5, 2, 2, 64}};
static u64 get_device(struct usb *u, u8 *p) {
    assert(u == device);
    memcpy(p, desc, sizeof(desc));
    return 0;
}
static u64 get_face(struct usb *u, u8 *p) {
    assert(u == device);
    memcpy(p, face, sizeof(face));
    return 0;
}
static u64 endpoint(struct usb *u, u8 index, u8 *p) {
    assert(u == device && index < 3);
    memcpy(p, eps[index], 7);
    return 0;
}
static u64 ctrl(struct usb *u, u8 *r, u32 dir, u32 wait, void *p, u64 n, u32 *status) {
    (void)u;
    (void)r;
    (void)dir;
    (void)wait;
    (void)p;
    (void)n;
    (void)status;
    assert(0);
    return 1;
}
static unsigned timeout;
static u64 read_irq(struct usb *u, u8 id, void *p, u64 *n, u64 limit, u32 *status) {
    assert(u == device && id == 0x81 && *n == 16 && limit > 0);
    if (timeout) {
        *status = 0x40;
        return 0x8000000000000012ULL;
    }
    memset(p, 0xaa, 7);
    *n = 7;
    return 0;
}
int main(void) {
    struct usb u = {.descriptor = get_device,
                    .interface = get_face,
                    .endpoint = endpoint,
                    .control = ctrl,
                    .bulk = read_irq,
                    .transfer = {read_irq}};
    device = &u;
    assert(identify(&u, &ep));
    for (int i = 0; i < 8; ++i) {
        face[i] ^= 1;
        assert(!identify(&u, &ep));
        face[i] ^= 1;
    }
    for (int i = 7; i < 12; ++i) {
        desc[i] ^= 1;
        assert(!identify(&u, &ep));
        desc[i] ^= 1;
    }
    eps[1][2] = 0x81;
    assert(!identify(&u, &ep));
    eps[1][2] = 0x82;
    eps[1][4] = 32;
    assert(!identify(&u, &ep));
    eps[1][4] = 64;
    memset(desc + 4, 0, 3);
    put(desc + 10, 0x33);
    assert(identify(&u, &ep));
    u8 buf[64];
    polling = 1;
    assert(receive_interrupt(buf) == 7 && buf[6] == 0xaa);
    timeout = 1;
    assert(receive_interrupt(buf) == 0);
    polling = 2;
    assert(receive_interrupt(buf) == 0);
    for (int i = 0; i < 2 * SLOTS; ++i) {
        buf[0] = i;
        notify(buf, 1, 0, 0);
        buf[0] = 0xff;
        assert(receive_interrupt(buf) == 1 && buf[0] == i);
    }
    for (int i = 0; i < SLOTS; ++i) notify(buf, 1, 0, 0);
    assert(lost);
    int error = setjmp(back);
    if (!error) {
        receive_interrupt(buf);
        assert(0);
    }
    assert(error == 0x205);
    lost = head = tail = 0;
    notify(buf, 65, 0, 0);
    assert(lost && head == tail);
    return 0;
}
