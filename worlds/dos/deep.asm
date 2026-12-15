; DEEP RELAY. An original DOS game about recovering power in a flooded mine.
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
    mov si,level
    mov di,map
    mov cx,30*16
    rep movsb
    mov word [pos],30*14+1
    mov word [upper],30*5+5
    mov word [upper+2],1
    mov word [lower],30*11+25
    mov word [lower+2],-1
    mov byte [state],0
    mov byte [score],'0'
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
    mov bx,[pos]
    mov ah,1
    int 16h
    jz body
    xor ah,ah
    int 16h
    cmp al,27
    je exit
    or al,20h
    cmp al,'r'
    je reset
    cmp byte [state],1
    ja draw
    mov byte [state],1
    cmp ah,4bh
    je left
    cmp al,'a'
    je left
    cmp ah,4dh
    je right
    cmp al,'d'
    je right
    cmp ah,48h
    je up
    cmp al,'w'
    je up
    cmp ah,50h
    je down
    cmp al,'s'
    je down
    mov di,bx
    add di,29
    cmp al,'z'
    je dig
    add di,2
    cmp al,'x'
    jne body
dig:
    cmp byte [map+di],'#'
    jne body
    mov byte [map+di],' '
    mov ax,9000
    call sound
    jmp body
left:
    dec bx
    jmp testmove
right:
    inc bx
    jmp testmove
up:
    cmp byte [map+bx],'H'
    jne body
    sub bx,30
    jmp testmove
down:
    add bx,30
testmove:
    mov al,[map+bx]
    cmp al,'#'
    je body
    cmp al,'|'
    je body
    mov [pos],bx
body:
    cmp byte [state],1
    jne draw
    mov bx,[pos]
    test byte [clock],1
    jnz collect
    cmp byte [map+bx],'H'
    je collect
    call unsupported
    jnz collect
    add bx,30
    mov [pos],bx
collect:
    cmp byte [map+bx],'*'
    jne draw
    mov byte [map+bx],' '
    inc byte [score]
    mov ax,1400
    call sound
    cmp byte [score],'9'
    jne draw
    mov byte [state],3
draw:
    mov es,[buf]
    xor di,di
    mov ax,1010h
    mov cx,32000
    rep stosw
    mov si,title
    mov bl,0bh
    mov di,320*4+12
    call text
    mov si,count
    mov bl,0eh
    mov di,320*4+224
    call text
    xor bx,bx
tiles:
    call locate
    mov al,[map+bx]
    cmp al,'H'
    je ladder
    cmp al,'*'
    je cell
    cmp al,'|'
    je wall
    cmp al,'#'
    jne nexttile
    mov ax,0909h
    mov cx,5
    rep stosw
    add di,310
    mov al,1
    mov dl,6
    mov dh,9
    call box
    jmp nexttile
wall:
    mov dx,090ah
    mov al,8
    call box
    jmp nexttile
ladder:
    add di,2
    mov cx,10
.rung:
    mov byte [es:di],3
    mov byte [es:di+5],3
    test cl,3
    jnz .n
    mov dword [es:di+1],0b0b0b0bh
.n:
    add di,320
    loop .rung
    jmp nexttile
cell:
    add di,320*2+2
    mov dx,0606h
    mov al,0eh
    call box
    mov word [es:di-320*5+1],0f0fh
nexttile:
    inc bx
    cmp bx,30*16
    jb tiles
    mov si,upper
    call sentry
    mov si,lower
    call sentry
    mov bx,[pos]
    call locate
    add di,1
    mov ax,0f0fh
    mov cx,4
    rep stosw
    add di,312
    mov dx,0803h
    mov al,0bh
    call box
    mov word [es:di-320*2+4],1010h
    inc di
    mov dx,0604h
    mov al,0fh
    call box
    mov word [es:di],0b0bh
    mov word [es:di+4],0b0bh
    mov word [es:di+320],0b0bh
    mov word [es:di+324],0b0bh
    mov di,320*178+12
    mov si,keys
    mov bl,7
    call text
    mov di,320*190+13
    mov si,tools
    mov bl,3
    call text
    cmp byte [state],2
    jb show
    mov di,320*79+38
    mov al,0
    mov dx,244
    mov dh,dl
    mov dl,22
    call box
    mov di,320*86+56
    mov bl,0ch
    mov si,loss
    cmp byte [state],3
    jne .msg
    mov si,win
    mov bl,0ah
.msg:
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
; ZF means the tile below has no support. A cell is collectible air.
unsupported:
    mov al,[map+bx+30]
    cmp al,' '
    je .done
    cmp al,'*'
.done:
    ret

; Each sentry owns a tile and a signed horizontal stride. Check support
; before each patrol step. While unsupported the only possible motion is down.
advance:
    mov bx,[si]
    cmp byte [state],1
    jne .done
%ifdef EVOLVE
    ; Point the controller at the live board, including the next legal moves.
    call unsupported
    sete byte [px_args]
    mov word [px_mask],7
    jnz .solid
    or word [px_mask],8
.solid:
    mov [px_args+2],bx
    mov ax,[si+2]
    mov [px_args+4],ax
    mov ax,[pos]
    mov [px_args+6],ax
    mov ax,[clock]
    and ax,7
    mov [px_args+8],ax
    call px_call
    cmp word [px_choice],1
    je .done
    cmp word [px_choice],2
    je .patrol
    cmp word [px_choice],3
    je .fall
%ifdef SKIP_FALL
    ; Regression fixture only, reproducing the original patrol error.
    jmp .patrol
%endif
%endif
    call unsupported
    jnz .patrol
.fall:
    test byte [clock],1
    jnz .done
    add bx,30
    jmp .commit
.patrol:
    test byte [clock],7
    jnz .done
    mov ax,bx
    xor dx,dx
    mov cx,30
    div cx
    cmp dx,5
    ja .right
    mov word [si+2],1
.right:
    cmp dx,25
    jb .step
    mov word [si+2],-1
.step:
    add bx,[si+2]
.commit:
    mov [si],bx
.done:
    ret
sentry:
    call advance
    cmp bx,[pos]
    jne .safe
    cmp byte [state],1
    jne .safe
    mov byte [state],2
    mov ax,8900
    call sound
.safe:
    call locate
    add di,640
    mov dx,0906h
    mov al,0ch
    call box
    mov dword [es:di-320*4+2],0f0f0f0fh
    ret
locate:
    push dx
    mov ax,bx
    xor dx,dx
    mov cx,30
    div cx
    imul di,ax,320*10
    imul ax,dx,10
    add di,ax
    add di,320*16+10
    pop dx
    ret
box:
    push di
    movzx cx,dh
    rep stosb
    pop di
    add di,320
    dec dl
    jnz box
    ret
sound:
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
buf dw 0
pos dw 0
upper dw 0,0
lower dw 0,0
clock dw 0
last dw 0
state db 0
title db 'D E E P   R E L A Y  1.1',0
count db 'CELLS '
score db '0/9',0
keys db 'ARROWS / WASD  MOVE     Z X  CUT ROCK',0
tools db 'R  RESET    ESC  DOS    AVOID RED',0
loss db 'SENTRY CONTACT   R / RETRY',0
win db 'POWER RESTORED   R / AGAIN',0
level:
    db '|                            |'
    db '|                            |'
    db '|   *           *           *|'
    db '|#H###########H###########H##|'
    db '| H           H           H  |'
    db '|*H           H        *  H  |'
    db '|######H############H######H#|'
    db '|      H            H      H |'
    db '|      H*           H     *H |'
    db '|##H#########H#########H#####|'
    db '|  H         H         H     |'
    db '| *H         H         H     |'
    db '|#####H###########H########H#|'
    db '|     H           H        H |'
    db '|     H           H    *   H |'
    db '||||||||||||||||||||||||||||||'
map times 30*16 db 0

%ifdef EVOLVE
%define PX_SCHEMA "sentry:gap tile stride player beat:local wait patrol fall"
%include "decision.inc"
%endif
