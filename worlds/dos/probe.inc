; Optional mode 13h experiment for small, explicitly selected COM files.
; The resident answers status/read pairs from the foreground DOS program.
; No player key contents are read or sent. No writes to program memory.
bios16 dd 0
extent dw 0
owner dw 0
pending dw 0
consumed dw 0
last_tick dw 0
poll_number dw 0
locations dw 0,0
arrows dw 0,4800h,4d00h,5000h,4b00h

poll:
    pushf
    cmp word [cs:extent],0
    je .pass
    cmp ah,1
    ja .pass
    push bp
    mov bp,sp
    push ds
    push es
    pushad
    cld
    mov dx,[bp+6]               ; return CS, not a selector supplied in a packet
    mov bx,[bp+4]
    sub bx,2
    cmp bx,100h
    jb .skip
    lea si,[bx-0feh]
    cmp si,[cs:extent]
    ja .skip
    mov es,dx
    cmp word [es:bx],16cdh
    jne .skip
    mov cx,40h
    mov ds,cx
    cmp byte [49h],13h
    jne .skip
    push cs
    pop es
    cmp word [cs:owner],0
    jne .known
    push ax
    push bx
    mov ah,51h
    pushf
    call far [cs:previous]       ; DOS foreground PSP must be the calling segment
    cmp bx,dx
    pop bx
    pop ax
    jne .skip
    mov [cs:owner],dx
.known:
    cmp dx,[cs:owner]
    jne .skip
    cmp word [cs:pending],0
    jne .answer
    cmp ah,1
    jne .skip
    mov ax,[6ch]
    cmp ax,[cs:last_tick]
    je .skip
    mov [cs:last_tick],ax
    mov cx,[1ah]
    cmp cx,[1ch]                 ; yield to queued player input
    jne .skip
    push cs
    pop ds
    mov [request+6],bx
    mov byte [event],'O'
    inc word [poll_number]
    mov ax,[poll_number]
    mov [request+4],ax
    mov ax,[consumed]
    mov [request+8],ax
    mov word [consumed],0
    mov di,request+10
    xor ax,ax
    mov cx,251
    rep stosw
    mov bx,[locations]
    or bx,bx
    jz .full
    ; After discovery send only two measured words. Never put addresses
    ; from the controller into the program or write through them.
    mov byte [event],'G'
    mov si,[locations+2]
    push ds
    mov ds,[owner]
    mov ax,[bx]
    mov cx,[si]
    pop ds
    mov [request+10],ax
    mov [request+12],cx
    call send
    jc .disable
    jmp .read
.full:
    xor bx,bx
.chunk:
    mov [request+10],bx
    mov cx,[extent]
    sub cx,bx
    cmp cx,496
    jbe .copy
    mov cx,496
.copy:
    mov [request+12],cx
    lea si,[bx+100h]
    mov di,request+16
    push ds
    mov ds,[owner]
    rep movsb
    pop ds
    call send
    jc .disable
    mov bx,[request+10]
    add bx,[request+12]
    cmp bx,[extent]
    jb .chunk
.read:
    mov byte [sector],17
    call receive
    jc .disable
    cmp dword [buffer],'PXO'
    jne .disable
    mov ax,[buffer+6]
    cmp ax,[poll_number]
    jne .disable
    cmp word [buffer+4],8
    jne .key
    mov ax,[extent]
    add ax,0ffh                 ; last byte is not a valid word start
    mov si,[buffer+10]
    mov di,[buffer+12]
    cmp si,100h
    jb .disable
    cmp di,100h
    jb .disable
    cmp si,ax
    jae .disable
    cmp di,ax
    jae .disable
    mov [locations],si
    mov [locations+2],di
.key:
    mov ax,[buffer+8]
    cmp ax,1
    jb .skip
    cmp ax,4
    ja .skip
    mov [pending],ax
.answer:
    popad
    pop es
    pop ds
    push bx
    mov bx,[cs:pending]
    test ah,ah
    jnz .available
    mov [cs:consumed],bx
    mov word [cs:pending],0
.available:
    shl bx,1
    mov ax,[cs:arrows+bx]
    pop bx
    and word [bp+8],0ffbfh      ; ZF clear on a successful status query
    pop bp
    popf
    iret
.disable:
    mov word [cs:extent],0
.skip:
    popad
    pop es
    pop ds
    pop bp
.pass:
    popf
    jmp far [cs:bios16]
