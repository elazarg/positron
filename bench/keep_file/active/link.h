/* Supplied by the resident boot application to its built-in editor.
 * The optional callback may only edit the live draft and count its text. */
struct session {
    struct ticket source;
    void *(*commit)(void *, const u8 *, void (*)(int));
    void *(*retry)(const u8 *);
    int (*usb_first)(void);
};
#define FILE_HANDOFF struct session
