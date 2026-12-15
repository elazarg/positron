; Ask the installed guest drivers, independently of the host's configuration.
bits 16
org 100h
    mov ax,4300h
    int 2fh
    cmp al,80h
    jne .no_xms
    mov ax,4310h
    int 2fh
    mov [entry],bx
    mov [entry+2],es
    mov ah,08h
    call far [entry]
    mov ax,dx
    mov bx,10
    mov di,digits+4
.next:
    xor dx,dx
    div bx
    add dl,'0'
    mov [di],dl
    dec di
    test ax,ax
    jnz .next
    mov dx,info
    jmp .mouse
.no_xms:
    mov dx,missing
.mouse:
    mov ah,9
    int 21h
    mov ax,3533h
    int 21h
    mov ax,es
    or ax,bx
    jz .absent
    xor ax,ax
    int 33h
    test ax,ax
    jz .absent
    mov dx,found
    jmp .show
.absent:
    mov dx,none
.show:
    mov ah,9
    int 21h
    mov ax,4c00h
    int 21h

entry dd 0
info db 'XMS  '
digits db '    0 KiB free',13,10,'$'
missing db 'XMS unavailable',13,10,'$'
found db 'Mouse driver installed',13,10,'$'
none db 'Mouse driver unavailable',13,10,'$'
