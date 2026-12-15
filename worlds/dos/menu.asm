; Real-mode 80x25 game selector. Return the 1-based selection to PLAY.BAT.
; The drive provider appends a count byte and fixed 64-column rows at "catalog".
bits 16
org 100h

    mov ax,3
    int 10h
    mov ax,0b800h
    mov es,ax
    cmp byte [80h],0
    jne welcome
    mov ax,0100h
    mov cx,2000h
    int 10h
.draw:
    xor di,di
    mov ax,1720h
    mov cx,2000
    rep stosw
    mov di,160*2+14
    mov si,title
    mov ah,1bh
    call write
    mov di,160*4+14
    mov si,label
    mov ah,17h
    call write
    mov di,160*21+14
    mov si,hint
    mov ah,1eh
    call write
    mov di,160*22+14
    mov si,tip
    mov ah,17h
    call write
    mov di,160*6+14
    xor bx,bx
    mov bl,[first]
    mov si,bx
    shl si,6
    add si,catalog+1
    mov dx,14
.row:
    mov ah,1fh
    cmp bl,[active]
    jne .ordinary
    mov ah,30h
.ordinary:
    mov cx,64
.char:
    lodsb
    stosw
    loop .char
    add di,32
    inc bl
    cmp bl,[catalog]
    jae .key
    dec dx
    jnz .row
.key:
    xor ax,ax
    int 16h
    cmp al,27
    je .escape
    cmp al,13
    je .go
    cmp ah,48h
    je .up
    cmp ah,50h
    jne .key
    mov al,[active]
    inc al
    cmp al,[catalog]
    jae .key
    mov [active],al
    sub al,[first]
    cmp al,14
    jb .draw
    inc byte [first]
    jmp .draw
.up:
    cmp byte [active],0
    je .key
    dec byte [active]
    mov al,[active]
    cmp al,[first]
    jae .draw
    dec byte [first]
    jmp .draw
.escape:
    mov byte [active],255
.go:
    mov ax,3
    int 10h
    mov al,[active]
    inc al
    mov ah,4ch
    int 21h

welcome:
    mov di,160+4
    mov si,title
    mov ah,0bh
    call write
    mov di,160*3+4
    mov si,cmd1
    mov ah,0fh
    call write
    mov di,160*4+4
    mov si,cmd2
    mov ah,07h
    call write
    mov di,160*5+4
    mov si,cmd3
    mov ah,07h
    call write
    mov di,160*6+4
    mov si,cmd5
    mov ah,07h
    call write
    mov di,160*8+4
    mov si,cmd4
    mov ah,07h
    call write
    mov dx,0a00h
    xor bh,bh
    mov ah,2
    int 10h
%ifdef OPTIMISTIC
    jmp resident
%else
    mov ax,4c00h
    int 21h
%endif
write:
    lodsb
    test al,al
    jz .done
    stosw
    jmp write
.done:
    ret

first db 0
active db 0
title db 'P O S I T R O N    /    MS-DOS  ',179,'    VGA    ',179,'    Sound Blaster 16',0
label db 'GAME LIBRARY                     Select a program to run',0
hint db 24,25,'  Move        ENTER  Start        ESC  Return to DOS',0
tip db 'To install queued games, press ESC and type LOAD.',0
cmd1 db 'PLAY             Browse games and setup programs',0
cmd2 db 'DRIFT            Fly the neon course    ',17,' ',16,'   ESC to quit',0
cmd3 db 'CD GAMES         Explore your folders    DIR lists files',0
cmd5 db 'PCINFO           Check mouse and extended memory',0
cmd4 db 'LOAD  Install queued games and reboot       OFF  Shut down',0
%ifdef OPTIMISTIC
%include "live.inc"
%endif
catalog:
