/*
 * Tuned Linux HTTP server for the specialization benchmark.
 *
 * Same kernel, firmware, modules, address and byte-exact response as
 * server.c. This PID 1 adds the user-space tunings that a pinned binary
 * kernel allows. Each is switched on by a letter in `positron.tune=` on the
 * kernel command line, so one binary serves every calibration candidate and
 * the trial's command line records exactly what ran:
 *
 *   s     serve from a non-blocking accept/read spin loop instead of epoll
 *   aN    pin the server to hart N
 *   iN    route the NIC interrupt to hart N (/proc/irq/<n>/smp_affinity of
 *         the interrupt whose action is virtio0, after the driver loads)
 *   hN    keep hart N out of wfi with a spinning child process
 *   bN    net.core.busy_poll = busy_read = N microseconds
 *   m     send the response with MSG_MORE so the FIN rides on the data
 *
 * Every setting is read back from the kernel and printed on the console
 * before the ready marker, and /proc/interrupts is printed once after the
 * tenth connection, which falls inside the unscored warm-up.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;
typedef signed long i64;

#define AF_INET 2
#define SOCK_STREAM 1
#define SOCK_DGRAM 2
#define SOCK_NONBLOCK 0x800
#define SOL_SOCKET 1
#define SO_REUSEADDR 2
#define IPPROTO_TCP 6
#define TCP_NODELAY 1
#define IFF_UP 1
#define MSG_MORE 0x8000
#define EAGAIN 11
#define SIGCHLD 17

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
#define SYS_MKDIRAT 34
#define SYS_MOUNT 40
#define SYS_OPENAT 56
#define SYS_CLOSE 57
#define SYS_READ 63
#define SYS_WRITE 64
#define SYS_EXIT_GROUP 94
#define SYS_SCHED_SETAFFINITY 122
#define SYS_SCHED_GETAFFINITY 123
#define SYS_SOCKET 198
#define SYS_BIND 200
#define SYS_LISTEN 201
#define SYS_SENDTO 206
#define SYS_SETSOCKOPT 208
#define SYS_CLONE 220
#define SYS_ACCEPT4 242
#define SYS_FINIT_MODULE 273

#define AT_FDCWD -100
#define O_WRONLY 1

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

struct epoll_event {
    u32 events;
    u64 data;
};

struct tuning {
    int spin;
    int more;
    i64 server_hart; /* -1: not pinned */
    i64 irq_hart;
    i64 hot_hart;
    i64 busy_poll;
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

#define syscall1(n, a) syscall6((n), (i64)(a), 0, 0, 0, 0, 0)
#define syscall3(n, a, b, c) syscall6((n), (i64)(a), (i64)(b), (i64)(c), 0, 0, 0)
#define syscall4(n, a, b, c, d) \
    syscall6((n), (i64)(a), (i64)(b), (i64)(c), (i64)(d), 0, 0)

static void zero(void *pointer, u64 length)
{
    volatile u8 *bytes = (volatile u8 *)pointer;
    while (length != 0) {
        *bytes++ = 0;
        --length;
    }
}

static u64 length_of(const char *text)
{
    u64 length = 0;
    while (text[length] != 0)
        ++length;
    return length;
}

static i64 write_all(i64 fd, const u8 *bytes, u64 length)
{
    u64 written = 0;
    while (written < length) {
        i64 result = syscall3(SYS_WRITE, fd, bytes + written, length - written);
        if (result <= 0)
            return result;
        written += (u64)result;
    }
    return (i64)written;
}

static void say(const char *text)
{
    write_all(1, (const u8 *)text, length_of(text));
}

static void fail(const char *why)
{
    say("POSITRON_TUNE_ERROR ");
    say(why);
    say("\n");
    write_all(1, FAILED, sizeof(FAILED) - 1);
    for (;;)
        asm volatile("" ::: "memory");
}

/* Print `label` and the first bytes of a file, so the console log is the
 * kernel's own account of each setting. */
static void show(const char *label, const char *path)
{
    static u8 buffer[4096];
    i64 fd = syscall4(SYS_OPENAT, AT_FDCWD, path, 0, 0);
    i64 count;

    say("POSITRON_TUNE ");
    say(label);
    say(": ");
    if (fd < 0) {
        say("(unreadable)\n");
        return;
    }
    count = syscall3(SYS_READ, fd, buffer, sizeof(buffer));
    syscall1(SYS_CLOSE, fd);
    if (count > 0)
        write_all(1, buffer, (u64)count);
    if (count <= 0 || buffer[count - 1] != '\n')
        say("\n");
}

static i64 put(const char *path, const char *text)
{
    i64 fd = syscall4(SYS_OPENAT, AT_FDCWD, path, O_WRONLY, 0);
    i64 result;

    if (fd < 0)
        return fd;
    result = syscall3(SYS_WRITE, fd, text, length_of(text));
    syscall1(SYS_CLOSE, fd);
    return result;
}

static void decimal(char out[24], u64 value)
{
    char digits[24];
    int count = 0;
    int index = 0;

    do {
        digits[count++] = (char)('0' + value % 10);
        value /= 10;
    } while (value != 0);
    while (count != 0)
        out[index++] = digits[--count];
    out[index] = 0;
}

static void hex(char out[24], u64 value)
{
    static const char table[] = "0123456789abcdef";
    char digits[24];
    int count = 0;
    int index = 0;

    do {
        digits[count++] = table[value & 15];
        value >>= 4;
    } while (value != 0);
    while (count != 0)
        out[index++] = digits[--count];
    out[index] = 0;
}

static void parse_tuning(struct tuning *tuning)
{
    static const char key[] = "positron.tune=";
    static u8 line[2048];
    i64 fd = syscall4(SYS_OPENAT, AT_FDCWD, "/proc/cmdline", 0, 0);
    i64 count;
    i64 index;
    i64 at = -1;

    tuning->spin = 0;
    tuning->more = 0;
    tuning->server_hart = -1;
    tuning->irq_hart = -1;
    tuning->hot_hart = -1;
    tuning->busy_poll = -1;
    if (fd < 0)
        fail("cannot read /proc/cmdline");
    count = syscall3(SYS_READ, fd, line, sizeof(line) - 1);
    syscall1(SYS_CLOSE, fd);
    if (count <= 0)
        fail("empty /proc/cmdline");
    line[count] = 0;

    for (index = 0; index + (i64)sizeof(key) - 1 <= count; ++index) {
        u64 offset = 0;
        while (offset < sizeof(key) - 1 && line[index + offset] == (u8)key[offset])
            ++offset;
        if (offset == sizeof(key) - 1) {
            at = index + (i64)offset;
            break;
        }
    }
    if (at < 0)
        return;
    while (at < count && line[at] > ' ') {
        u8 letter = line[at++];
        i64 number = -1;
        while (at < count && line[at] >= '0' && line[at] <= '9') {
            number = (number < 0 ? 0 : number * 10) + (line[at] - '0');
            ++at;
        }
        if (letter == ',')
            continue;
        if (letter == 's' && number < 0)
            tuning->spin = 1;
        else if (letter == 'm' && number < 0)
            tuning->more = 1;
        else if (letter == 'a' && number >= 0)
            tuning->server_hart = number;
        else if (letter == 'i' && number >= 0)
            tuning->irq_hart = number;
        else if (letter == 'h' && number >= 0)
            tuning->hot_hart = number;
        else if (letter == 'b' && number >= 0)
            tuning->busy_poll = number;
        else
            fail("unknown letter in positron.tune");
    }
}

/* Find the interrupt the NIC requested and bind it to one hart. The
 * kernel names the action after the virtio device, so the directory
 * /proc/irq/<n>/virtio0 exists for exactly that interrupt. */
static void route_nic_interrupt(i64 hart)
{
    char path[64];
    char number[24];
    char mask[24];
    u64 irq;

    hex(mask, 1UL << hart);
    for (irq = 1; irq < 256; ++irq) {
        static const char head[] = "/proc/irq/";
        static const char probe[] = "/virtio0";
        static const char knob[] = "/smp_affinity";
        u64 at = 0;
        u64 base;
        u64 index;
        i64 fd;

        decimal(number, irq);
        for (index = 0; head[index] != 0; ++index)
            path[at++] = head[index];
        for (index = 0; number[index] != 0; ++index)
            path[at++] = number[index];
        base = at;
        for (index = 0; probe[index] != 0; ++index)
            path[at++] = probe[index];
        path[at] = 0;
        fd = syscall4(SYS_OPENAT, AT_FDCWD, path, 0, 0);
        if (fd < 0)
            continue;
        syscall1(SYS_CLOSE, fd);
        at = base;
        for (index = 0; knob[index] != 0; ++index)
            path[at++] = knob[index];
        path[at] = 0;
        if (put(path, mask) < 0)
            fail("smp_affinity");
        show("NIC interrupt", path);
        return;
    }
    fail("no interrupt has a virtio0 action");
}

static i64 pin_to(i64 pid, i64 hart)
{
    u64 mask = 1UL << hart;
    return syscall3(SYS_SCHED_SETAFFINITY, pid, sizeof(mask), &mask);
}

static void show_affinity(const char *label, i64 pid)
{
    u64 mask = 0;
    char text[24];

    syscall3(SYS_SCHED_GETAFFINITY, pid, sizeof(mask), &mask);
    hex(text, mask);
    say("POSITRON_TUNE ");
    say(label);
    say(": 0x");
    say(text);
    say("\n");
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
    return syscall3(SYS_IOCTL, fd, operation, &request);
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
    if (syscall3(SYS_IOCTL, fd, SIOCGIFFLAGS, &request) < 0)
        goto failed;
    request.value.flags |= IFF_UP;
    if (syscall3(SYS_IOCTL, fd, SIOCSIFFLAGS, &request) < 0)
        goto failed;
    syscall1(SYS_CLOSE, fd);
    return 0;

failed:
    syscall1(SYS_CLOSE, fd);
    return -1;
}

static i64 load_module(const char *path)
{
    i64 fd = syscall4(SYS_OPENAT, AT_FDCWD, path, 0, 0);
    i64 result;

    if (fd < 0)
        return fd;
    result = syscall3(SYS_FINIT_MODULE, fd, "", 0);
    syscall1(SYS_CLOSE, fd);
    return result;
}

static i64 load_network_modules(void)
{
    if (load_module("/modules/failover.ko") < 0)
        return -1;
    if (load_module("/modules/net_failover.ko") < 0)
        return -2;
    if (load_module("/modules/virtio_net.ko") < 0)
        return -3;
    if (load_module("/modules/virtio_mmio.ko") < 0)
        return -4;
    return 0;
}

static i64 listening_socket(int nonblocking)
{
    struct sockaddr_in address;
    i64 fd;
    int one = 1;

    fd = syscall3(
        SYS_SOCKET,
        AF_INET,
        SOCK_STREAM | (nonblocking ? SOCK_NONBLOCK : 0),
        0
    );
    if (fd < 0)
        return fd;
    syscall6(SYS_SETSOCKOPT, fd, SOL_SOCKET, SO_REUSEADDR, (i64)&one, sizeof(one), 0);
    syscall6(SYS_SETSOCKOPT, fd, IPPROTO_TCP, TCP_NODELAY, (i64)&one, sizeof(one), 0);

    zero(&address, sizeof(address));
    address.family = AF_INET;
    address.port = 0x5000; /* htons(80), on this little-endian target. */
    if (syscall3(SYS_BIND, fd, &address, sizeof(address)) < 0)
        return -1;
    if (syscall3(SYS_LISTEN, fd, 128, 0) < 0)
        return -2;
    return fd;
}

static u64 served;

static void reply(i64 fd, const struct tuning *tuning)
{
    syscall6(
        SYS_SENDTO,
        fd,
        (i64)RESPONSE,
        sizeof(RESPONSE) - 1,
        tuning->more ? MSG_MORE : 0,
        0,
        0
    );
}

static void finished(void)
{
    if (++served == 10)
        show("interrupts after 10 connections", "/proc/interrupts");
}

static void serve_spin(const struct tuning *tuning)
{
    static u8 request[1024];
    i64 listener = listening_socket(1);

    if (listener < 0)
        fail("listen");
    write_all(1, READY, sizeof(READY) - 1);
    for (;;) {
        i64 client = syscall4(SYS_ACCEPT4, listener, 0, 0, SOCK_NONBLOCK);
        i64 received;

        if (client < 0)
            continue;
        do {
            received = syscall3(SYS_READ, client, request, sizeof(request));
        } while (received == -EAGAIN);
        if (received > 0)
            reply(client, tuning);
        syscall1(SYS_CLOSE, client);
        finished();
    }
}

static void serve_epoll(const struct tuning *tuning)
{
    static u8 request[1024];
    struct epoll_event event;
    struct epoll_event events[16];
    i64 listener = listening_socket(0);
    i64 poller;

    if (listener < 0)
        fail("listen");
    poller = syscall1(SYS_EPOLL_CREATE1, 0);
    if (poller < 0)
        fail("epoll_create1");
    zero(&event, sizeof(event));
    event.events = EPOLLIN;
    event.data = (u64)listener;
    if (syscall4(SYS_EPOLL_CTL, poller, EPOLL_CTL_ADD, listener, &event) < 0)
        fail("epoll_ctl");

    write_all(1, READY, sizeof(READY) - 1);
    for (;;) {
        i64 count = syscall6(SYS_EPOLL_PWAIT, poller, (i64)events, 16, -1, 0, 0);
        i64 index;

        if (count < 0)
            fail("epoll_pwait");
        for (index = 0; index < count; ++index) {
            i64 fd = (i64)events[index].data;
            if (fd == listener) {
                i64 client = syscall4(SYS_ACCEPT4, listener, 0, 0, 0);
                if (client < 0)
                    continue;
                zero(&event, sizeof(event));
                event.events = EPOLLIN | EPOLLERR | EPOLLHUP;
                event.data = (u64)client;
                if (syscall4(SYS_EPOLL_CTL, poller, EPOLL_CTL_ADD, client, &event) < 0)
                    syscall1(SYS_CLOSE, client);
            } else {
                i64 received = syscall3(SYS_READ, fd, request, sizeof(request));
                if (received > 0)
                    reply(fd, tuning);
                syscall1(SYS_CLOSE, fd);
                finished();
            }
        }
    }
}

__attribute__((section(".text.start"), noreturn))
void _start(void)
{
    struct tuning tuning;
    char text[24];

    syscall3(SYS_MKDIRAT, AT_FDCWD, "/proc", 0755);
    syscall3(SYS_MKDIRAT, AT_FDCWD, "/sys", 0755);
    if (syscall6(SYS_MOUNT, (i64)"proc", (i64)"/proc", (i64)"proc", 0, 0, 0) < 0)
        fail("mount /proc");
    syscall6(SYS_MOUNT, (i64)"sysfs", (i64)"/sys", (i64)"sysfs", 0, 0, 0);
    parse_tuning(&tuning);
    show("cmdline", "/proc/cmdline");

    if (load_network_modules() < 0)
        fail("modules");
    if (configure_interface() < 0)
        fail("interface");
    if (tuning.irq_hart >= 0)
        route_nic_interrupt(tuning.irq_hart);
    if (tuning.busy_poll >= 0) {
        decimal(text, (u64)tuning.busy_poll);
        if (put("/proc/sys/net/core/busy_poll", text) < 0)
            fail("busy_poll");
        if (put("/proc/sys/net/core/busy_read", text) < 0)
            fail("busy_read");
    }
    show("busy_poll", "/proc/sys/net/core/busy_poll");
    show("busy_read", "/proc/sys/net/core/busy_read");
    show("isolated", "/sys/devices/system/cpu/isolated");
    show("nohz_full", "/sys/devices/system/cpu/nohz_full");
    show("online", "/sys/devices/system/cpu/online");

    if (tuning.hot_hart >= 0) {
        i64 child = syscall6(SYS_CLONE, SIGCHLD, 0, 0, 0, 0, 0);
        if (child < 0)
            fail("clone");
        if (child == 0) {
            for (;;)
                asm volatile("" ::: "memory");
        }
        /* The parent pins and reads back the child, so the two never
         * write to the console at once. */
        if (pin_to(child, tuning.hot_hart) < 0)
            fail("pin spinner");
        show_affinity("spinner affinity", child);
    }
    if (tuning.server_hart >= 0 && pin_to(0, tuning.server_hart) < 0)
        fail("pin server");
    show_affinity("server affinity", 0);
    say(tuning.spin ? "POSITRON_TUNE loop: spin\n" : "POSITRON_TUNE loop: epoll\n");
    say(tuning.more ? "POSITRON_TUNE send: MSG_MORE\n" : "POSITRON_TUNE send: plain\n");

    if (tuning.spin)
        serve_spin(&tuning);
    else
        serve_epoll(&tuning);
    syscall1(SYS_EXIT_GROUP, 1);
    __builtin_unreachable();
}
