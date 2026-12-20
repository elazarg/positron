/* Single-processor handoff after ExitBootServices. No firmware table is kept. */
#include "platform.h"

#define P 1
#define RW 2
#define USER 4
#define UC 24
#define APIC_BASE 0x1b
#define EFER 0xc0000080
#define ADDRESS 0x000ffffffffff000ULL

_Alignas(16) u8 gate_stack[16384], emergency_stack[16384];
_Alignas(16) static u8 trap_stack[16384];
_Alignas(PAGE) static u64 tables[80][512];
_Alignas(PAGE) static u8 user_text[PAGE], user_stack[PAGE];
static unsigned next = 1;
static u64 apic;
static int extended;

struct __attribute__((packed)) pointer {
    u16 limit;
    u64 base;
};
struct __attribute__((packed)) tss64 {
    u32 unused;
    u64 rsp[3], reserved, ist[7], more;
    u16 zero, iomap;
};
struct interrupt {
    u16 low, selector;
    u8 ist, flags;
    u16 mid;
    u32 high, zero;
};

_Static_assert(sizeof(struct tss64) == 104, "long mode TSS");
_Static_assert(sizeof(struct interrupt) == 16, "64-bit gate");
static struct tss64 tss;
static struct interrupt idt[256];
static u64 gdt[] = {0, 0x00af9a000000ffff, 0x00cf92000000ffff,
                    0x00affa000000ffff, 0x00cff2000000ffff, 0, 0};
static const struct pointer gdtr = {sizeof(gdt)-1, (u64)gdt};
static const struct pointer idtr = {sizeof(idt)-1, (u64)idt};

extern void returned(void), expired(void), blocked(void), stray(void), spurious(void);
extern _Noreturn void take_over(u64 root, const struct pointer *, const struct pointer *);

static void vector(u8 n, void (*entry)(void), u8 flags, u8 ist) {
    u64 address = (u64)entry;
    idt[n] = (struct interrupt){address, 8, ist, flags, address >> 16, address >> 32, 0};
}

static void descriptors(void) {
    u64 base = (u64)&tss;
    tss.rsp[0] = (u64)trap_stack + sizeof(trap_stack);
    tss.ist[0] = (u64)emergency_stack + sizeof(emergency_stack);
    tss.iomap = sizeof(tss);
    gdt[5] = 0x890000000000ULL | (sizeof(tss)-1) |
             ((base & 0xffffff) << 16) | ((base & 0xff000000) << 32);
    gdt[6] = base >> 32;
    for (unsigned i = 0; i < 256; i++)
        vector(i, stray, 0x8e, 1);
#ifdef OPERATOR_LINK
    extern void divide_error(void), invalid_opcode(void);
    vector(0, divide_error, 0x8e, 0);
    vector(6, invalid_opcode, 0x8e, 0);
#endif
    vector(14, blocked, 0x8e, 0);
    vector(128, returned, 0xee, 0); /* Only this gate permits user INT. */
    vector(TIMER, expired, 0x8e, 0);
    vector(255, spurious, 0x8e, 0);
}

static u64 read_msr(u32 index) {
    u32 lo, hi;
    __asm__ volatile("rdmsr" : "=a"(lo), "=d"(hi) : "c"(index));
    return (u64)hi << 32 | lo;
}

static void write_msr(u32 index, u64 value) {
    __asm__ volatile("wrmsr" :: "c"(index), "a"((u32)value), "d"((u32)(value >> 32)) : "memory");
}

static void local_write(u32 offset, u32 value) {
    if (extended)
        write_msr(0x800 + offset/16, value);
    else
        *(volatile u32 *)(apic + offset) = value;
}

void timer_start(void) {
    /* Local APIC only. Accept the timer class above TPR during the spin.
     * The initial count is a liveness test, not a calibrated duration. */
    local_write(0x80, 0xd0);
    local_write(0xf0, 0x1ff);
    local_write(0x350, 1 << 16);
    local_write(0x320, TIMER);
    local_write(0x3e0, 3);  /* divide by 16 */
    local_write(0x380, 1000000);
}

void timer_finish(void) {
    local_write(0x320, (1 << 16) | TIMER);
    local_write(0xb0, 0);
}

u64 root_page(void) {
    return (u64)tables;
}

static void map(u64 virtual, u64 physical, u64 flags) {
    u64 *table = tables[0];
    if ((virtual | physical) & (PAGE-1) || virtual >= (1ULL << 47))
        failure(0x101);
    for (int shift = 39; shift > 12; shift -= 9) {
        u64 *entry = &table[(virtual >> shift) & 511];
        if (!*entry) {
            if (next == sizeof(tables)/sizeof(tables[0]))
                failure(0x102);
            *entry = (u64)tables[next++] | P | RW | USER;
        }
        table = (u64 *)(*entry & ADDRESS);
    }
    u64 *leaf = &table[(virtual >> 12) & 511];
    if (*leaf)
        failure(0x103);
    *leaf = physical | flags | P;
}

/* Map this very PE, using the linker section characteristics. Headers,
 * relocation data and padding are read-only and non-executable. */
static void map_image(const struct boot_info *boot) {
    const u8 *base = (const u8 *)boot->image_base;
    u64 size = boot->image_size;
    if (size < 64 || (boot->image_base & (PAGE-1)))
        failure(0x104);
    u64 pe = *(const u32 *)(base+60);
    if (pe+24 > size || *(const u32 *)(base+pe) != 0x4550)
        failure(0x105);
    u32 count = *(const u16 *)(base+pe+6);
    u64 first = pe+24 + *(const u16 *)(base+pe+20);
    if (first + count*40 > size)
        failure(0x106);
    for (u64 offset = 0; offset < size; offset += PAGE) {
        u64 flags = NX;
        for (unsigned i = 0; i < count; i++) {
            const u32 *s = (const u32 *)(base+first+i*40);
            if (offset < s[3] || offset - s[3] >= s[2])
                continue;
            flags = (s[9] & (1u<<29)) ? 0 : NX;
            if (s[9] & (1u<<31))
                flags |= RW;
            if (flags == RW)
                failure(0x107);
        }
        map((u64)base+offset, (u64)base+offset, flags);
    }
}

void install(const u8 *begin, const u8 *end) {
    u64 size = (u64)end - (u64)begin;
    if (!size || size > PAGE)
        failure(0x108);
    for (unsigned i = 0; i < PAGE; i++) {
        user_text[i] = i < size ? begin[i] : 0xcc;
        user_stack[i] = 0;
    }
    /* Serialize the rewritten instruction stream before re-entering CPL3. */
    u32 out[4];
    cpuid(0, out);
}

_Noreturn void activate(const struct boot_info *boot) {
    u32 out[4];
    cpuid(1, out);
    if (!(out[3] & (1 << 9)))
        failure(0x110);
    cpuid(0x80000001, out);
    if (!(out[3] & (1 << 20)))
        failure(0x111);
    u64 mode = read_msr(APIC_BASE);
    if (!(mode & (1 << 11)))
        failure(0x112);
    extended = !!(mode & (1 << 10));
    apic = mode & ADDRESS;
    if (!extended)
        map(apic, apic, UC | NX | RW);
    map_image(boot);
    u64 last = boot->framebuffer + (u64)boot->stride * boot->height * 4;
    for (u64 page = boot->framebuffer & ADDRESS; page < last; page += PAGE)
        map(page, page, UC | NX | RW);
#ifdef DISPLAY_BOOT
    extern struct boot_info second;
    if (second.framebuffer) {
        last = second.framebuffer + (u64)second.stride * second.height * 4;
        for (u64 page = second.framebuffer & ADDRESS; page < last; page += PAGE)
            map(page, page, UC | NX | RW);
    }
#endif
    /* The gate writes through private NX aliases. CPL3 sees only RX and RW/NX. */
    map(USER_CODE, (u64)user_text, USER);
    map(USER_TOP-PAGE, (u64)user_stack, USER | RW | NX);
    descriptors();
    write_msr(EFER, (read_msr(EFER) | (1 << 11)) & ~1ULL);
    u64 cr0;
    __asm__ volatile("mov %%cr0, %0" : "=r"(cr0));
    cr0 |= 1 << 16;
    __asm__ volatile("mov %0, %%cr0" :: "r"(cr0) : "memory");
    take_over(root_page(), &gdtr, &idtr);
}
