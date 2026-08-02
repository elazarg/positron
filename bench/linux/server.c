/*
 * Minimal Linux/epoll HTTP baseline for the M2 comparison.
 *
 * This binary is PID 1 in a minimal initramfs. It uses the Linux syscall ABI
 * directly so the benchmark does not depend on a cross libc, a distribution
 * userspace, or background daemons.  The machine configuration and raw Ethernet
 * client are shared with POSITRON; Linux supplies only its kernel TCP/IP stack.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;
typedef signed long i64;

#define AF_INET 2
#define SOCK_STREAM 1
#define SOCK_DGRAM 2
#define SOL_SOCKET 1
#define SO_REUSEADDR 2
#define IPPROTO_TCP 6
#define TCP_NODELAY 1
#define IFF_UP 1

#define SIOCGIFFLAGS 0x8913
#define SIOCSIFFLAGS 0x8914
#define SIOCSIFADDR 0x8916
#define SIOCSIFNETMASK 0x891c

#define EPOLLIN 1
#define EPOLLERR 8
#define EPOLLHUP 16
#define EPOLL_CTL_ADD 1

#define SYS_EPOLL_CREATE1 20
#define SYS_EPOLL_CTL 21
#define SYS_EPOLL_PWAIT 22
#define SYS_IOCTL 29
#define SYS_OPENAT 56
#define SYS_CLOSE 57
#define SYS_READ 63
#define SYS_WRITE 64
#define SYS_EXIT_GROUP 94
#define SYS_SOCKET 198
#define SYS_BIND 200
#define SYS_LISTEN 201
#define SYS_SETSOCKOPT 208
#define SYS_ACCEPT4 242
#define SYS_FINIT_MODULE 273

#define AT_FDCWD -100

struct sockaddr_in {
    u16 family;
    u16 port;
    u32 address;
    u8 zero[8];
};

struct ifreq {
    u8 name[16];
    union {
        struct sockaddr_in address;
        short flags;
        u8 padding[24];
    } value;
};

/* RISC-V uses the natural 16-byte Linux UAPI layout (only x86-64 packs it). */
struct epoll_event {
    u32 events;
    u64 data;
};

static const u8 RESPONSE[] =
    "HTTP/1.1 200 OK\r\n"
    "Content-Length: 19\r\n"
    "Content-Type: text/plain\r\n"
    "Connection: close\r\n"
    "\r\n"
    "hello from positron\n";

static const u8 READY[] = "POSITRON_LINUX_READY\n";
static const u8 FAILED[] = "POSITRON_LINUX_FAILED\n";

static inline i64 syscall1(i64 number, i64 arg0)
{
    register i64 a0 asm("a0") = arg0;
    register i64 a7 asm("a7") = number;
    asm volatile("ecall" : "+r"(a0) : "r"(a7) : "memory");
    return a0;
}

static inline i64 syscall3(i64 number, i64 arg0, i64 arg1, i64 arg2)
{
    register i64 a0 asm("a0") = arg0;
    register i64 a1 asm("a1") = arg1;
    register i64 a2 asm("a2") = arg2;
    register i64 a7 asm("a7") = number;
    asm volatile(
        "ecall"
        : "+r"(a0)
        : "r"(a1), "r"(a2), "r"(a7)
        : "memory"
    );
    return a0;
}

static inline i64 syscall4(
    i64 number,
    i64 arg0,
    i64 arg1,
    i64 arg2,
    i64 arg3
)
{
    register i64 a0 asm("a0") = arg0;
    register i64 a1 asm("a1") = arg1;
    register i64 a2 asm("a2") = arg2;
    register i64 a3 asm("a3") = arg3;
    register i64 a7 asm("a7") = number;
    asm volatile(
        "ecall"
        : "+r"(a0)
        : "r"(a1), "r"(a2), "r"(a3), "r"(a7)
        : "memory"
    );
    return a0;
}

static inline i64 syscall6(
    i64 number,
    i64 arg0,
    i64 arg1,
    i64 arg2,
    i64 arg3,
    i64 arg4,
    i64 arg5
)
{
    register i64 a0 asm("a0") = arg0;
    register i64 a1 asm("a1") = arg1;
    register i64 a2 asm("a2") = arg2;
    register i64 a3 asm("a3") = arg3;
    register i64 a4 asm("a4") = arg4;
    register i64 a5 asm("a5") = arg5;
    register i64 a7 asm("a7") = number;
    asm volatile(
        "ecall"
        : "+r"(a0)
        : "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a5), "r"(a7)
        : "memory"
    );
    return a0;
}

static void zero(void *pointer, u64 length)
{
    volatile u8 *bytes = (volatile u8 *)pointer;
    while (length != 0) {
        *bytes++ = 0;
        --length;
    }
}

static void interface_request(struct ifreq *request)
{
    static const u8 name[] = {'e', 't', 'h', '0'};
    u64 index;

    zero(request, sizeof(*request));
    for (index = 0; index < sizeof(name); ++index)
        request->name[index] = name[index];
}

static i64 set_interface_address(i64 fd, i64 operation, const u8 octets[4])
{
    struct ifreq request;
    u8 *address;

    interface_request(&request);
    request.value.address.family = AF_INET;
    address = (u8 *)&request.value.address.address;
    address[0] = octets[0];
    address[1] = octets[1];
    address[2] = octets[2];
    address[3] = octets[3];
    return syscall3(SYS_IOCTL, fd, operation, (i64)&request);
}

static i64 configure_interface(void)
{
    static const u8 address[4] = {10, 0, 2, 15};
    static const u8 netmask[4] = {255, 255, 255, 0};
    struct ifreq request;
    i64 fd;

    fd = syscall3(SYS_SOCKET, AF_INET, SOCK_DGRAM, 0);
    if (fd < 0)
        return fd;
    if (set_interface_address(fd, SIOCSIFADDR, address) < 0)
        goto failed;
    if (set_interface_address(fd, SIOCSIFNETMASK, netmask) < 0)
        goto failed;

    interface_request(&request);
    if (syscall3(SYS_IOCTL, fd, SIOCGIFFLAGS, (i64)&request) < 0)
        goto failed;
    request.value.flags |= IFF_UP;
    if (syscall3(SYS_IOCTL, fd, SIOCSIFFLAGS, (i64)&request) < 0)
        goto failed;
    syscall1(SYS_CLOSE, fd);
    return 0;

failed:
    syscall1(SYS_CLOSE, fd);
    return -1;
}

static i64 write_all(i64 fd, const u8 *bytes, u64 length)
{
    u64 written = 0;
    while (written < length) {
        i64 result = syscall3(
            SYS_WRITE,
            fd,
            (i64)(bytes + written),
            length - written
        );
        if (result <= 0)
            return result;
        written += (u64)result;
    }
    return (i64)written;
}

static void fail(void)
{
    write_all(1, FAILED, sizeof(FAILED) - 1);
    for (;;)
        asm volatile("" ::: "memory");
}

static i64 load_module(const u8 *path)
{
    static const u8 empty[] = "";
    i64 fd = syscall4(SYS_OPENAT, AT_FDCWD, (i64)path, 0, 0);
    i64 result;

    if (fd < 0)
        return fd;
    result = syscall3(SYS_FINIT_MODULE, fd, (i64)empty, 0);
    syscall1(SYS_CLOSE, fd);
    return result;
}

static i64 load_network_modules(void)
{
    static const u8 failover[] = "/modules/failover.ko";
    static const u8 net_failover[] = "/modules/net_failover.ko";
    static const u8 virtio_net[] = "/modules/virtio_net.ko";
    static const u8 virtio_mmio[] = "/modules/virtio_mmio.ko";

    if (load_module(failover) < 0)
        return -1;
    if (load_module(net_failover) < 0)
        return -2;
    if (load_module(virtio_net) < 0)
        return -3;
    if (load_module(virtio_mmio) < 0)
        return -4;
    return 0;
}

static i64 listening_socket(void)
{
    struct sockaddr_in address;
    i64 fd;
    int one = 1;

    fd = syscall3(SYS_SOCKET, AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return fd;
    syscall6(
        SYS_SETSOCKOPT,
        fd,
        SOL_SOCKET,
        SO_REUSEADDR,
        (i64)&one,
        sizeof(one),
        0
    );
    syscall6(
        SYS_SETSOCKOPT,
        fd,
        IPPROTO_TCP,
        TCP_NODELAY,
        (i64)&one,
        sizeof(one),
        0
    );

    zero(&address, sizeof(address));
    address.family = AF_INET;
    address.port = 0x5000; /* htons(80), on this little-endian target. */
    if (syscall3(SYS_BIND, fd, (i64)&address, sizeof(address)) < 0)
        return -1;
    if (syscall3(SYS_LISTEN, fd, 128, 0) < 0)
        return -2;
    return fd;
}

static void serve(void)
{
    struct epoll_event event;
    struct epoll_event events[16];
    u8 request[1024];
    i64 listener;
    i64 poller;

    listener = listening_socket();
    if (listener < 0)
        fail();
    poller = syscall1(SYS_EPOLL_CREATE1, 0);
    if (poller < 0)
        fail();

    zero(&event, sizeof(event));
    event.events = EPOLLIN;
    event.data = (u64)listener;
    if (syscall4(SYS_EPOLL_CTL, poller, EPOLL_CTL_ADD, listener, (i64)&event) < 0)
        fail();

    write_all(1, READY, sizeof(READY) - 1);
    for (;;) {
        i64 count = syscall6(
            SYS_EPOLL_PWAIT,
            poller,
            (i64)events,
            16,
            -1,
            0,
            0
        );
        i64 index;

        if (count < 0)
            fail();
        for (index = 0; index < count; ++index) {
            i64 fd = (i64)events[index].data;
            if (fd == listener) {
                i64 client = syscall4(SYS_ACCEPT4, listener, 0, 0, 0);
                if (client < 0)
                    continue;
                zero(&event, sizeof(event));
                event.events = EPOLLIN | EPOLLERR | EPOLLHUP;
                event.data = (u64)client;
                if (syscall4(
                        SYS_EPOLL_CTL,
                        poller,
                        EPOLL_CTL_ADD,
                        client,
                        (i64)&event
                    ) < 0) {
                    syscall1(SYS_CLOSE, client);
                }
            } else {
                i64 received = syscall3(SYS_READ, fd, (i64)request, sizeof(request));
                if (received > 0)
                    write_all(fd, RESPONSE, sizeof(RESPONSE) - 1);
                syscall1(SYS_CLOSE, fd);
            }
        }
    }
}

__attribute__((section(".text.start"), noreturn))
void _start(void)
{
    if (load_network_modules() < 0)
        fail();
    if (configure_interface() < 0)
        fail();
    serve();
    syscall1(SYS_EXIT_GROUP, 1);
    __builtin_unreachable();
}
