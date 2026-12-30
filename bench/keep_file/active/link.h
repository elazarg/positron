/* Supplied by the resident boot application to its built-in editor.
 * The only input besides the current volume is a digest of the closed file. */
struct session {
    struct ticket source;
    void *(*commit)(void *, const u8 *);
};
#define FILE_HANDOFF struct session
