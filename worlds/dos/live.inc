; Optional resident extension for the MS-DOS 4 COMMAND.COM console reader.
; Run only from the startup banner. The command interpreter still performs
; input editing, parsing, redirection and program execution.
resident:
    ; Install only if the running provider offers a live endpoint. Booting a
    ; saved image elsewhere must never write console data to the real disk.
    push cs
    pop es
    mov bx,buffer
    mov cx,49
    mov dx,80h
    mov ax,0201h
    int 13h
    jc .skip
    cmp dword [buffer],'PXL1'
    je .install
.skip:
    mov ax,4c00h
    int 21h
.install:
    mov ax,[16h]                     ; parent PSP (the command interpreter)
    mov [shell],ax
    mov ax,3521h
    int 21h
    mov [previous],bx
    mov [previous+2],es
    mov dx,console
    mov ax,2521h
    int 21h
    mov ax,352fh
    int 21h
    mov [multiplex],bx
    mov [multiplex+2],es
    mov dx,decide
    mov ax,252fh
    int 21h
%ifdef DISCOVER
    mov ax,3516h
    int 21h
    mov [bios16],bx
    mov [bios16+2],es
    mov dx,poll
    mov ax,2516h
    int 21h
%endif
    mov dx,finish_live
    add dx,15
    shr dx,4
    mov ax,3100h
    int 21h

%ifdef DISCOVER
%include "probe.inc"
%endif

; Optional program interface. The resident extension alone does disk I/O.
; A COM without this extension therefore never writes to the reserved track.
multiplex dd 0
caller dw 0
decide:
    pushf
    cmp ax,0d7a1h
    jne .other
    cmp bx,5850h
    jne .other
    pushad
    push es
    push ds
    push cs
    pop es
    cld
    mov [cs:caller],dx
    mov si,dx
    mov di,request
    mov cx,128
    rep movsw
    xor ax,ax
    mov cx,128
    rep stosw
    push cs
    pop ds
    mov byte [sector],17
    call send
    jc .done
    call receive
    jc .done
    cmp dword [buffer],'PXJ'
    jne .done
    cmp word [buffer+4],10
    jne .done
    mov eax,[buffer+6]
    cmp eax,[request+4]
    jne .done
    ; Echo only the matched generation and action into the caller's buffer.
    pop es
    push es
    mov di,[caller]
    add di,256
    mov si,buffer+10
    mov cx,3
    rep movsw
.done:
    pop ds
    pop es
    popad
    popf
    iret
.other:
    popf
    jmp far [cs:multiplex]

console:
    pushf
    cmp ax,4b00h
    je .exec
    cmp ah,0ah
    jne .other
    push bx
    mov bx,dx
    cmp byte [bx],128                ; shell's UCOMBUF
    pop bx
    jne .other
.exec:
    push ax
    push bx
    mov ah,51h
    pushf
    call far [cs:previous]
    cmp bx,[cs:shell]
    pop bx
    pop ax
    jne .other
%ifdef DISCOVER
    mov word [cs:extent],0
%endif
    cmp ax,4b00h
    je launching
    popf
    pushf
    pusha
    push ds
    push es
    push cs
    pop ds
    push cs
    pop es
    cld
    mov byte [event],'T'             ; shell is ready again after the last program
    mov byte [line],0
    call report
    call receive
    pop es
    pop ds
    popa
    popf
    pushf
    call far [cs:previous]           ; DOS owns line input, including Ctrl-C
    pushf
    pusha
    push ds
    push es
    mov [cs:input],dx
    mov [cs:input+2],ds
    mov [cs:ss_save],ss
    mov [cs:sp_save],sp
    mov ax,cs
    mov ss,ax
    mov sp,finish_live
    sti
    mov es,ax
    cld
    mov si,dx
    inc si
    xor cx,cx
    lodsb
    mov cl,al
    mov di,line
    rep movsb
    xor al,al
    stosb
    push cs
    pop ds
    cmp byte [line],0
    je .return
    call offer
    cmp byte [visible],0
    je .return
    mov ax,0500h                    ; restore the untouched shell page
    int 10h
    mov byte [visible],0
.return:
    mov ss,[ss_save]
    mov sp,[sp_save]
    pop es
    pop ds
    popa
    popf
    iret
.other:
    popf
    jmp far [cs:previous]

; Observe the shell's EXEC, including launches by BAT files. Only a name
; registered by the operator gets the extra read, bounded to 64 KiB. The
; provider digests those bytes privately. DOS remains responsible for EXEC.
launching:
    pushad
    push ds
    push es
    mov [cs:ss_save],ss
    mov [cs:sp_save],sp
    mov ax,cs
    mov ss,ax
    mov sp,finish_live
    sti
    mov es,ax
    cld
    mov si,dx
    mov di,line
    mov cx,128
.copy:
    lodsb
    stosb
    test al,al
    jz .report
    loop .copy
    jmp .done
.report:
    push cs
    pop ds
    mov byte [event],'L'
    call report
    jc .done
    call receive
    jc .done
    cmp byte [buffer+2],'H'
    jne .done
    mov dx,line
    mov ax,3d00h
    int 21h
    jc .failed
    mov [handle],ax
    mov bp,131                    ; 130 * 506 > 65536, plus EOF
.read:
    mov bx,[handle]
    mov cx,506
    mov dx,request+6
    mov ah,3fh
    int 21h
    jc .error
    or ax,ax
    jz .closed
    mov [request+4],ax
    mov byte [event],'B'
    call send
    jc .error
    dec bp
    jnz .read
.error:
    call .close
.failed:
    mov byte [event],'U'
    jmp .result
.closed:
    call .close
    mov byte [event],'Z'
.result:
    call send
    call receive
%ifdef DISCOVER
    jc .done
    cmp dword [buffer],'PXK'
    jne .done
    mov ax,[buffer+6]
    cmp ax,3968
    ja .done
    mov [extent],ax
    xor ax,ax
    mov [owner],ax
    mov [pending],ax
    mov [consumed],ax
    mov [poll_number],ax
    mov [locations],ax
%endif
.done:
    mov ss,[ss_save]
    mov sp,[sp_save]
    pop es
    pop ds
    popad
    popf
    jmp far [cs:previous]
.close:
    mov bx,[handle]
    mov ah,3eh
    int 21h
    ret

; Only BIOS sectors in the unused first track carry these messages. The
; provider consumes them before they reach the persistent image.
report:
    mov ah,19h
    int 21h
    add al,'A'
    mov [drive],al
    xor dx,dx
    mov si,curdir
    mov ah,47h
    int 21h
    ; Last four text rows through the cursor, with attributes removed.
    mov ah,03h
    xor bh,bh
    int 10h
    xor ax,ax
    mov al,dh
    sub ax,3
    jnc .row
    xor ax,ax
.row:
    imul si,ax,160
    mov di,screen
    mov cx,314
    push ds
    mov ax,0b800h
    mov ds,ax
.copy:
    lodsw
    stosb
    loop .copy
    pop ds
    mov byte [sector],17
    jmp send

offer:
    mov byte [event],'Q'
    mov word [handle],-1
    call report
    jc .exit
.next:
    call receive
    jc .failed
    cmp word [buffer],'PX'
    jne .failed
    mov al,[buffer+2]
    mov dx,buffer+6
    mov cx,[buffer+4]
    cmp cx,506
    ja .failed
    cmp al,'I'
    je .print
    cmp al,'V'
    je .page
    cmp al,'S'
    je .probe
    cmp al,'W'
    je .wait
    cmp al,'D'
    je .mkdir
    cmp al,'F'
    je .file
    cmp al,'B'
    je .bytes
    cmp al,'C'
    je .close
    cmp al,'P'
    je .exit
    cmp al,'R'
    jne .failed
    cmp cx,126
    ja .failed
    les di,[input]
    inc di
    mov al,cl
    stosb
    mov si,dx
    rep movsb
    mov al,13
    stosb
    push cs
    pop es
.exit:
    ret
; The opening becomes ordinary terminal output. Later work must continue
; from the printed line, even if the operator times out or the player exits.
.print:
    cmp cx,78
    ja .failed
    mov ax,0500h
    int 10h
    mov byte [visible],0
    mov si,buffer+6
    mov bx,7
    mov ah,0eh
    mov al,13
    int 10h
    mov al,10
    int 10h
    jcxz .endline
.character:
    lodsb
    int 10h
    loop .character
.endline:
    mov al,13
    int 10h
    mov al,10
    int 10h
    jmp .next
; Double buffer the title on VGA pages 1 and 2. Show only complete pages.
.page:
    cmp cx,500
    jne .failed
    movzx di,byte [buffer+3]
    cmp di,7
    ja .failed
    mov ah,0fh
    int 10h
    cmp al,3
    jne .next
    cmp ah,80
    jne .next
    cmp byte [visible],0
    jne .updating
    test bh,bh
    jnz .next
.updating:
    mov bl,1
    cmp byte [visible],1
    jne .target
    inc bl
.target:
    movzx ax,bl
    shl ax,12
    imul di,500
    add di,ax
    mov ax,0b800h
    mov es,ax
    mov si,buffer+6
    mov cx,250
    rep movsw
    push cs
    pop es
    cmp byte [buffer+3],7
    jne .next
    mov [visible],bl
    mov ah,05h
    mov al,bl
    int 10h
    jmp .next
; Read the actual attributes through DOS. No host-side FAT scan or stale
; inventory after the player creates, deletes or renames a program.
.probe:
    mov ax,4300h
    int 21h
    mov byte [event],'N'
    jc .result
    and cl,10h
    cmp cl,[buffer+3]
    jne .result
    mov byte [event],'Y'
.result:
    call send
    jc .failed
    jmp .next
.wait:
    mov ah,1
    int 16h
    jz .idle
    xor ah,ah
    int 16h
    cmp al,27
    jne .idle
    les di,[input]
    mov word [es:di+1],0d00h
    push cs
    pop es
    mov byte [event],'X'
    jmp .signal
.idle:
    cmp byte [visible],0
    je .sleep
    movzx di,byte [visible]
    shl di,12
    add di,16*160+25*2
    mov ax,0b800h
    mov es,ax
    xor ah,ah
    int 1ah
    shr dx,1
    and dx,7
    inc dx
    mov cx,8
.dot:
    mov ax,19fah
    cmp cx,dx
    jne .paint
    mov ax,1efeh
.paint:
    stosw
    add di,6
    loop .dot
    push cs
    pop es
.sleep:
    sti
    hlt
    jmp .next
.mkdir:
    mov ah,39h
    int 21h
    jnc .next
    ; Existing directories are fine. Check attributes on failure.
    mov ax,4300h
    int 21h
    jc .failed
    test cx,10h
    jz .failed
    jmp .next
.file:
    xor cx,cx
    mov ah,5bh                       ; DOS create-new, never truncate
    int 21h
    jc .failed
    mov [handle],ax
    jmp .next
.bytes:
    mov bx,[handle]
    mov ah,40h
    int 21h
    jc .failed
    cmp ax,cx
    jne .failed
    jmp .next
.close:
    mov bx,[handle]
    mov word [handle],-1
    mov ah,3eh
    int 21h
    jc .failed
    jmp .next
.failed:
    mov bx,[handle]
    cmp bx,-1
    je .report
    mov ah,3eh
    int 21h
.report:
    mov byte [event],'E'
.signal:
    call send
    call receive
    ret

send:
    mov ax,0301h
    mov bx,request
    mov cx,9
    mov dx,80h
    int 13h
    ret
receive:
    mov ax,0201h
    mov bx,buffer
    xor cx,cx
    mov cl,[sector]
    xor byte [sector],30h            ; alternate sectors 17 / 33 past stdio buffers
    mov dx,80h
    int 13h
    ret

shell dw 0
previous dd 0
input dd 0
ss_save dw 0
sp_save dw 0
handle dw 0
sector db 0
visible db 0
request db 'PX1'
event db 0
drive db 0
curdir times 65 db 0
line times 128 db 0
screen times 314 db 0
buffer times 512 db 0
times 1024 db 0
finish_live:
