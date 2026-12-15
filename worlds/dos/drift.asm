; DRIFT / an original 16-bit DOS flight game. Mode 13h, keyboard and speaker.
bits 16
org 100h
    cld
    mov ax,cs
    add ax,2000h
    cmp ax,[2]
    jae quit
    sub ax,1000h
    mov [buffer],ax
    mov dx,save
    mov ax,3d00h
    int 21h
    jc video
    mov bx,ax
    mov cx,2
    mov dx,best
    mov ah,3fh
    int 21h
    mov ah,3eh
    int 21h
video:
    mov ax,13h
    int 10h
    mov ax,1130h
    mov bh,3
    int 10h
    mov [font],bp
    mov [font+2],es
    mov ax,40h
    mov gs,ax
    mov ax,[gs:6ch]
    or ax,1
    mov [seed],ax
restart:
    mov byte [phase],0
    mov word [x],160
    mov word [cxgate],160
    mov word [y],0
    mov word [points],0
frame:
    mov ax,[gs:6ch]
    cmp ax,[last]
    je frame
    mov [last],ax
    call silent
    inc word [clock]
.key:
    mov ah,1
    int 16h
    jz .move
    xor ah,ah
    int 16h
    cmp al,27
    je finish
    cmp al,' '
    je .start
    cmp al,13
    je .start
    cmp ah,4bh
    je .left
    or al,20h
    cmp al,'a'
    je .left
    cmp ah,4dh
    je .right
    cmp al,'d'
    jne .key
.right:
    cmp word [x],294
    jae .key
    add word [x],8
    jmp .key
.left:
    cmp word [x],26
    jbe .key
    sub word [x],8
    jmp .key
.start:
    cmp byte [phase],2
    je restart_now
    mov byte [phase],1
    jmp .key
.move:
    cmp byte [phase],1
    jne draw
    mov ax,[points]
    shr ax,1
    cmp ax,6
    jbe .speed
    mov ax,6
.speed:
    add ax,5
    add [y],ax
    cmp word [y],164
    jb draw
    mov ax,[x]
    sub ax,[cxgate]
    add ax,32
    cmp ax,64
    ja .lost
    inc word [points]
    mov ax,1200
    call tone
    mov word [y],0
    mov ax,[seed]
    imul ax,25173
    add ax,13849
    mov [seed],ax
    xor dx,dx
    mov bx,208
    div bx
    add dx,56
    mov [cxgate],dx
    jmp draw
.lost:
    mov byte [phase],2
    mov ax,9600
    call tone
    mov ax,[points]
    cmp ax,[best]
    jbe draw
    mov [best],ax
    call store
    jmp draw
restart_now:
    mov byte [phase],1
    mov word [points],0
    mov word [y],0
    mov word [x],160
    mov word [cxgate],160
draw:
    mov es,[buffer]
    xor di,di
    mov ax,1010h
    mov cx,32000
    rep stosw
    ; Three star fields at different rates.
    mov bx,7
.star:
    imul ax,bx,1069
    add ax,[clock]
    test bl,1
    jz .slow
    add ax,[clock]
.slow:
    xor dx,dx
    mov cx,200
    div cx
    imul di,dx,320
    imul ax,bx,37
    xor dx,dx
    mov cx,306
    div cx
    add di,dx
    mov al,19h
    test bl,3
    jnz .dim
    mov al,0bh
.dim:
    mov [es:di+6],al
    inc bx
    cmp bx,132
    jb .star
    ; Illuminated rails and a moving gate with an 80-pixel opening.
    mov di,320*18+8
    mov cx,181
.rails:
    mov word [es:di],0911h
    mov word [es:di+302],1109h
    add di,320
    loop .rails
    mov di,[y]
    add di,18
    imul di,di,320
    mov dx,5
.beam:
    push di
    add di,10
    mov cx,[cxgate]
    sub cx,50
    mov al,05h
    cmp dx,5
    jne .low
    mov al,0dh
.low:
    rep stosb
    mov word [es:di-2],0f0dh
    add di,80
    mov cx,270
    sub cx,[cxgate]
    rep stosb
    sub di,310
    add di,[cxgate]
    mov word [es:di+40],0d0fh
    pop di
    add di,320
    dec dx
    jnz .beam
    ; Ship with swept wings and a pulsing exhaust.
    mov di,[x]
    add di,320*171
    mov bx,1
.ship:
    push di
    mov cx,bx
    mov al,0bh
    rep stosb
    pop di
    inc di
    mov byte [es:di-1],0fh
    add di,318
    add bx,2
    cmp bx,19
    jb .ship
    add di,7
    mov ax,0e0ch
    mov [es:di],ax
    mov [es:di+3],ax
    test byte [clock],1
    jnz .short
    mov [es:di+320],ax
    mov [es:di+323],ax
.short:
    mov si,brand
    mov di,320*5+10
    mov bl,0bh
    call text
    mov si,score
    mov di,320*5+102
    mov bl,0fh
    call text
    mov ax,[points]
    call number
    mov si,record
    mov di,320*5+222
    mov bl,0eh
    call text
    mov ax,[best]
    call number
    cmp byte [phase],1
    je .show
    mov di,320*66+28
    mov dx,54
.box:
    mov al,01h
    mov cx,264
    rep stosb
    add di,56
    dec dx
    jnz .box
    mov si,intro
    cmp byte [phase],0
    je .title
    mov si,lost
.title:
    mov di,320*75+72
    mov bl,0fh
    call text
    mov si,keys
    mov di,320*90+48
    mov bl,0bh
    call text
    mov si,start
    mov di,320*105+64
    mov bl,0eh
    call text
.show:
    push ds
    mov ax,0a000h
    mov es,ax
    mov ds,[buffer]
    xor di,di
    xor si,si
    mov cx,32000
    rep movsw
    pop ds
    jmp frame
number:
    mov si,digits+5
    mov cx,5
    mov bp,10
.next:
    xor dx,dx
    div bp
    add dl,'0'
    dec si
    mov [si],dl
    loop .next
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
    ret
silent:
    in al,61h
    and al,0fch
    out 61h,al
    ret
store:
    mov ah,3ch
    xor cx,cx
    mov dx,save
    int 21h
    jc .done
    mov bx,ax
    mov cx,2
    mov dx,best
    mov ah,40h
    int 21h
    mov ah,3eh
    int 21h
.done:
    ret
finish:
    call silent
    mov ax,3
    int 10h
quit:
    mov ax,4c00h
    int 21h

buffer dw 0
font dd 0
clock dw 0
last dw 0
phase db 0
seed dw 0
x dw 160
y dw 0
cxgate dw 160
points dw 0
best dw 0
brand db 'D R I F T',0
score db 'GATES ',0
record db 'BEST ',0
digits db '00000',0
intro db '   FLY THROUGH THE GAP',0
lost db '      COURSE ENDED',0
keys db '  LEFT / RIGHT    or    A / D',0
start db 'SPACE  Launch   ESC  DOS',0
save db 'C:\PTOOLS\DRIFT.HI',0
