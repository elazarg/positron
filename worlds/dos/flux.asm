; Flux. Light the floating circuit and dodge the red pulses.
bits 16
org 100h
    cld
    mov ax,cs
    add ax,1000h
    mov [buf],ax
    mov ax,13h
    int 10h
    mov ax,1130h
    mov bh,3
    int 10h
    mov [font],bp
    mov [font+2],es
    mov ax,40h
    mov gs,ax
reset:
    push ds
    pop es
    mov di,tiles
    mov cx,36
    xor ax,ax
    rep stosb
    mov byte [pos],0
    mov byte [tiles],1
    mov byte [left],35
    mov byte [bad],35
    mov byte [phase],0
    mov byte [hop],0
    mov word [clock],0
frame:
    mov ax,[gs:6ch]
    cmp ax,[last]
    je frame
    mov [last],ax
    inc word [clock]
    in al,61h
    and al,0fch
    out 61h,al
    mov ah,1
    int 16h
    jz update
    xor ah,ah
    int 16h
    cmp al,27
    je exit
    cmp al,' '
    je reset
    cmp byte [phase],1
    ja draw
    cmp byte [hop],0
    jne update
    or al,20h
    mov bl,[pos]
    mov dl,bl
    xor bh,bh
    mov cl,al
    mov ch,ah
    mov ax,bx
    mov dh,6
    div dh
    cmp ch,48h
    je ur
    cmp cl,'e'
    je ur
    cmp ch,50h
    je dlft
    cmp cl,'a'
    je dlft
    cmp ch,4bh
    je ul
    cmp cl,'q'
    je ul
    cmp ch,4dh
    je dr
    cmp cl,'d'
    jne update
dr:
    cmp ah,5
    je update
    inc bl
    jmp move
ul:
    test ah,ah
    jz update
    dec bl
    jmp move
ur:
    test al,al
    jz update
    sub bl,6
    jmp move
dlft:
    cmp al,5
    je update
    add bl,6
move:
    mov byte [phase],1
    mov [from],dl
    mov [pos],bl
    mov byte [hop],4
    mov ax,2100
    cmp byte [tiles+bx],0
    jne tone
    mov byte [tiles+bx],1
    dec byte [left]
    mov ax,1300
    jnz tone
    mov byte [phase],2
    mov ax,700
tone:
    push ax
    mov al,0b6h
    out 43h,al
    pop ax
    out 42h,al
    mov al,ah
    out 42h,al
    in al,61h
    or al,3
    out 61h,al
update:
    cmp byte [phase],1
    jne draw
    test byte [clock],15
    jnz check
    mov al,[bad]
    cmp al,[pos]
    je lost
    jb more
    sub al,7
    cmp al,[pos]
    jb less
    inc al
    jmp enemy
less:
    mov al,[bad]
    dec al
    jmp enemy
more:
    mov al,[pos]
    sub al,[bad]
    cmp al,6
    mov al,[bad]
    jb one
    add al,5
one:
    inc al
enemy:
    mov [bad],al
check:
    mov al,[bad]
    cmp al,[pos]
    jne draw
    cmp byte [hop],1
    ja draw
lost:
    mov byte [phase],3
draw:
    mov es,[buf]
    xor di,di
    mov ax,1010h
    mov cx,32000
    rep stosw
    mov di,320*6+12
    mov si,title
    mov bl,0bh
    call text
    mov di,320*6+179
    mov si,goal
    mov bl,0eh
    call text
    mov di,320*184+12
    mov si,help
    mov bl,07h
    call text
    xor bx,bx
tile:
    mov al,bl
    call locate
    mov al,1
    add di,320*6
    call diamond
    sub di,320*6
    mov al,9
    cmp byte [tiles+bx],0
    je gray
    mov al,3
gray:
    call diamond
    mov al,8
    cmp byte [tiles+bx],0
    je dark
    mov al,0bh
dark:
    mov dx,di
    sub di,320*3
    mov cx,3
.glow:
    mov word [es:di-3],0
    mov [es:di-1],al
    mov [es:di],al
    mov [es:di+1],al
    add di,320
    loop .glow
    inc bx
    cmp bx,36
    jb tile
    mov al,[bad]
    call locate
    sub di,320*9
    mov ah,0ch
    call orb
    mov al,[pos]
    call locate
    cmp byte [hop],0
    je landed
    push di
    mov al,[from]
    call locate
    pop bx
    sub di,bx
    movzx cx,byte [hop]
    imul di,cx
    sar di,2
    add di,bx
    mov bx,cx
    movzx ax,byte [arc+bx]
    imul ax,320
    sub di,ax
    dec byte [hop]
landed:
    sub di,320*9
    mov ah,0eh
    call orb
    mov si,start
    mov bl,0fh
    cmp byte [phase],1
    je show
    cmp byte [phase],0
    je message
    mov si,won
    cmp byte [phase],2
    je message
    mov si,fail
    mov bl,0ch
message:
    mov di,320*166+48
    call text
show:
    push ds
    mov ax,0a000h
    mov es,ax
    mov ds,[buf]
    xor si,si
    xor di,di
    mov cx,32000
    rep movsw
    pop ds
    jmp frame
exit:
    mov ax,3
    int 10h
    mov ax,4c00h
    int 21h

locate:
    push bx
    xor ah,ah
    mov bl,6
    div bl
    movzx di,ah
    xor ah,ah
    imul di,320*12+22
    imul ax,320*12-22
    add di,ax
    add di,320*32+160
    pop bx
    ret
diamond:
    pusha
    sub di,320*10
    mov bx,1
    mov dx,2
    mov bp,21
.line:
    push di
    sub di,bx
    mov cx,bx
    shl cx,1
    rep stosb
    pop di
    add di,320
    cmp bp,11
    jne .next
    neg dx
.next:
    add bx,dx
    dec bp
    jnz .line
    popa
    ret
orb:
    mov al,ah
    mov cx,11
    mov bx,2
    mov dx,1
.draw:
    push cx
    push di
    sub di,bx
    mov cx,bx
    shl cx,1
    rep stosb
    pop di
    pop cx
    cmp cx,6
    jne .n
    neg dx
.n:
    add bx,dx
    add di,320
    loop .draw
    mov word [es:di-320*8-2],0f0fh
    mov word [es:di-320*7-2],0f0fh
    ret
text:
    lodsb
    test al,al
    jz .end
    xor ah,ah
    shl ax,3
    lfs bp,[font]
    add bp,ax
    push di
    mov dx,8
.row:
    mov al,[fs:bp]
    inc bp
    mov cx,8
.bit:
    shl al,1
    jnc .skip
    mov [es:di],bl
.skip:
    inc di
    loop .bit
    add di,312
    dec dx
    jnz .row
    pop di
    add di,8
    jmp text
.end:
    ret
buf dw 0
font dd 0
clock dw 0
last dw 0
pos db 0
from db 0
bad db 0
left db 0
phase db 0
hop db 0
arc db 0,8,12,8,0
tiles times 36 db 0
title db 'F L U X   /   01',0
goal db 'LIGHT ALL TILES',0
help db 'ARROWS  HOP    SPACE  RESET   ESC DOS',0
start db 'Q E / A D  MOVE    AVOID RED',0
fail db 'PULSE HIT     SPACE TO RETRY',0
won db 'ALL LIT!      SPACE TO REPLAY',0
