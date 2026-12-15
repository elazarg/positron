; A cooperative call to the live DOS resident extension. The guest owns
; the state. A missing extension or an invalid action selects local behavior.
; Declare PX_SCHEMA and set [px_mask] and [px_args] before calling.
px_call:
    pushad
    inc dword [px_seq]
    mov dword [px_reply],0
    mov word [px_reply+4],0
    mov ax,0d7a1h
    mov bx,5850h
    mov dx,px_request
    int 2fh
    mov ax,[px_reply+4]
    cmp ax,15
    ja .local
    bt [px_mask],ax
    jnc .local
    mov edx,[px_reply]
    mov [px_generation],edx
    jmp .done
.local:
    xor ax,ax
    mov dword [px_generation],0
.done:
    mov [px_choice],ax
    popad
    ret

px_request db 'PX1J'
px_seq dd 0
px_generation dd 0
px_choice dw 0
px_mask dw 1
px_args times 16 dw 0
db PX_SCHEMA,0
times 256-($-px_request) db 0
px_reply times 6 db 0
