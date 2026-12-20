# Microsoft x64 ABI. All three stacks and every descriptor live in the image.
.text
.globl take_over
take_over:
    leaq gate_stack+16384(%rip), %rsp
    lgdt (%rdx)
    pushq $8
    leaq 1f(%rip), %rax
    pushq %rax
    lretq
1:
    movw $0x10, %ax
    movw %ax, %ss
    movw %ax, %ds
    movw %ax, %es
    movw $0x28, %ax
    ltr %ax
    lidt (%r8)
    movq %cr4, %rax
    andq $-131201, %rax  # clear PGE and PCIDE, invalidate global firmware translations
    movq %rax, %cr4
    movq %rcx, %cr3
    subq $32, %rsp
    call active
    ud2

# No suspended supervisor frame is handed to user code. Each launch is fresh.
.globl enter_user
enter_user:
    movw $0x23, %ax
    movw %ax, %ds
    movw %ax, %es
    pushq $0x23
    pushq %rdx
    pushq %r8
    pushq $0x1b
    pushq %rcx
    movq %r9, %rcx
    xorl %eax, %eax
    xorl %ebx, %ebx
    xorl %edx, %edx
    xorl %esi, %esi
    xorl %edi, %edi
    xorl %ebp, %ebp
    xorl %r8d, %r8d
    xorl %r9d, %r9d
    xorl %r10d, %r10d
    xorl %r11d, %r11d
    xorl %r12d, %r12d
    xorl %r13d, %r13d
    xorl %r14d, %r14d
    xorl %r15d, %r15d
    iretq

# Normalize the CPU exception frame. Only #PF has an error word here.
#ifdef OPERATOR_LINK
.globl divide_error, invalid_opcode
divide_error:
    pushq $0
    pushq $0
    jmp report
invalid_opcode:
    pushq $0
    pushq $6
    jmp report
#endif
.globl returned, blocked, expired, stray, spurious
returned:
    pushq $0
    pushq $128
    jmp report
blocked:
    pushq $14
    jmp report
expired:
    pushq $0
    pushq $238
report:
#ifdef OPERATOR_LINK
    cmpq $0x1b, 24(%rsp)  # vector, error, IP, CS. Supervisor faults stay fatal.
    jne stray
#endif
    cld
    movq %rsp, %rcx
    movq %rax, %rdx
    movq %cr2, %r8
    leaq gate_stack+16384-32(%rip), %rsp
    call caught
    ud2

spurious:
    iretq
stray:
    cli
    cld
    leaq emergency_stack+16384-32(%rip), %rsp
    movl $0xff, %ecx
    call failure
    ud2

# Tiny position-independent test programs copied to the one user RX page.
.globl answer, forbidden, spin, successor, challenge, programs_end
answer:
    movl $42, %eax
    int $0x80
forbidden:
    movq (%rcx), %rax
    int $0x80
spin:
    incq %rax
    pause
    jmp spin
successor:
    movl $43, %eax
    int $0x80
challenge:
    movq %rcx, %rax
    int $0x80
programs_end:
