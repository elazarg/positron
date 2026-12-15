; Prism Break. Standalone real-mode DOS .COM, VGA, 386+.
bits 16
org 100h
    cld
    mov ax,13h
    int 10h
    mov ax,1130h
    mov bh,3
    int 10h
    mov [font],bp
    mov [font+2],es
    push word 40h
    pop gs
    mov ax,cs
    add ax,1000h
    mov es,ax
reset:
    mov word [remaining],50
    mov word [paddle],138
    mov byte [state],0
    mov byte [lives],3
    mov cx,50
    mov si,bricks
.init:
    mov byte [si],1
    inc si
    loop .init
frame:
    mov ax,[gs:6ch]
    cmp ax,[tick]
    je frame
    mov [tick],ax
    mov ah,1
    int 16h
    jz update
    xor ah,ah
    int 16h
    cmp al,27
    je quit
    cmp al,' '
    je .serve
    or al,32
    cmp al,'r'
    je reset
    cmp ah,4bh
    je .left
    cmp al,'a'
    je .left
    cmp ah,4dh
    je .right
    cmp al,'d'
    jne update
.right:
%ifdef EVOLVE
    mov byte [manual],1
%endif
    add word [paddle],14
    cmp word [paddle],270
    jbe update
    mov word [paddle],270
    jmp update
.left:
%ifdef EVOLVE
    mov byte [manual],1
%endif
    sub word [paddle],14
    cmp word [paddle],6
    jge update
    mov word [paddle],6
    jmp update
.serve:
    cmp byte [state],1
    je update
    ja reset
    mov byte [state],1
    mov word [vx],2
    mov word [vy],-3
update:
    cmp byte [state],1
    je .move
    ja paint
    mov ax,[paddle]
    add ax,20
    mov [ballx],ax
    mov word [bally],175
    jmp paint
.move:
%ifdef EVOLVE
    ; Manual paddle movement wins over assistance on this tick.
    cmp byte [manual],0
    mov byte [manual],0
    jne .physics
    mov ax,[ballx]
    sub ax,[paddle]
    sub ax,20
    mov [px_args],ax
    mov ax,[bally]
    mov [px_args+2],ax
    mov ax,[vy]
    mov [px_args+4],ax
    mov ax,[paddle]
    mov [px_args+6],ax
    mov word [px_mask],7
    call px_call
    cmp word [px_choice],1
    jne .right
    sub word [paddle],4
    cmp word [paddle],6
    jge .physics
    mov word [paddle],6
    jmp .physics
.right:
    cmp word [px_choice],2
    jne .physics
    add word [paddle],4
    cmp word [paddle],270
    jbe .physics
    mov word [paddle],270
.physics:
%endif
    mov ax,[ballx]
    add ax,[vx]
    cmp ax,5
    jl .edge
    cmp ax,311
    jle .x
.edge:
    neg word [vx]
    mov ax,[ballx]
.x:
    mov [ballx],ax
    mov ax,[bally]
    add ax,[vy]
    cmp ax,15
    jge .y
    neg word [vy]
    mov ax,15
.y:
    mov [bally],ax
    cmp ax,177
    jl .hit
    cmp ax,180
    jg .miss
    cmp word [vy],0
    jl paint
    mov ax,[ballx]
    sub ax,[paddle]
    cmp ax,-3
    jl paint
    cmp ax,43
    jg paint
    mov word [vy],-3
    mov word [bally],176
    sub ax,20
    sar ax,3
    jnz .aim
    inc ax
.aim:
    mov [vx],ax
    jmp paint
.miss:
    cmp ax,195
    jb paint
    mov byte [state],0
    dec byte [lives]
    jnz update
    mov byte [state],2
    jmp paint
.hit:
    ; Use the leading edge of the ball at the brick grid.
    cmp word [vy],0
    jl .up
    add ax,3
.up:
    sub ax,28
    cmp ax,59
    ja paint
    mov bl,12
    div bl
    cmp ah,10
    jae paint
    mov bl,10
    mul bl
    mov si,ax
    mov ax,[ballx]
    sub ax,8
    cmp ax,299
    ja paint
    mov bl,30
    div bl
    xor ah,ah
    add si,ax
    cmp byte [bricks+si],0
    je paint
    mov byte [bricks+si],0
    neg word [vy]
    dec word [remaining]
    jnz paint
    mov byte [state],3
paint:
    xor di,di
    mov ax,0101h
    mov cx,32000
    rep stosw
    mov di,13*320+3
    mov bx,314
    mov dx,1
    mov al,9
    call rect
    mov di,14*320+3
    mov bx,2
    mov dx,184
    call rect
    mov di,14*320+315
    mov dx,184
    call rect
    mov di,28*320+10
    xor si,si
    xor bp,bp
.row:
    mov cx,10
.col:
    cmp byte [bricks+si],0
    je .skip
    mov al,[colors+bp]
    mov bx,28
    mov dx,10
    call rect
    mov dx,1
    mov al,15
    call rect
.skip:
    inc si
    add di,30
    loop .col
    add di,12*320-300
    inc bp
    cmp bp,5
    jb .row
    mov di,[paddle]
    add di,181*320
    mov bx,44
    mov dx,5
    mov al,11
    call rect
    inc di
    mov dx,2
    mov bx,42
    mov al,15
    call rect
    imul di,[bally],320
    add di,[ballx]
    mov bx,4
    mov dx,4
    mov al,14
    call rect
    mov si,title
    mov di,3*320+8
    mov bl,11
    call text
    mov al,[lives]
    add al,'0'
    mov [number],al
    mov si,hud
    mov di,3*320+178
    mov bl,15
    call text
    mov si,help
    mov di,190*320+25
    mov bl,7
    call text
    cmp byte [state],1
    je .flip
    mov si,ready
    jb .message
    mov si,over
    cmp byte [state],2
    je .message
    mov si,win
.message:
    mov di,125*320+80
    mov bl,14
    call text
.flip:
    push ds
    push es
    pop ds
    push word 0a000h
    pop es
    xor di,di
    xor si,si
    mov cx,16000
    rep movsd
    push ds
    pop es
    pop ds
    jmp frame
quit:
    mov ax,3
    int 10h
    mov ax,4c00h
    int 21h
rect:
    push cx
    push di
.row:
    mov cx,bx
    rep stosb
    sub di,bx
    add di,320
    dec dx
    jnz .row
    pop di
    pop cx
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
font dd 0
tick dw 0
remaining dw 0
state db 0
paddle dw 138
ballx dw 158
bally dw 175
vx dw 0
vy dw 0
lives db 3
colors db 13,12,14,10,11
bricks times 50 db 1
title db 'P R I S M  /  BREAK',0
hud db 'LIVES '
number db '3   ESC DOS',0
help db 'ARROWS or A/D   SPACE serve   R new',0
ready db ' SPACE  /  LAUNCH',0
over db 'OUT OF LIGHT   SPACE',0
win db 'ALL CLEAR!     SPACE',0

%ifdef EVOLVE
manual db 0
%define PX_SCHEMA "paddle:offset height vy left:local left right"
%include "decision.inc"
%endif
