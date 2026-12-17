/* Keep the measured dashboard intact. Esc lends its surface to the
 * receiver's local console. Only the console handles the typed bytes. */
#define positron dashboard
#include "observer.c"
#undef positron

/* A new upload can overwrite scene before validation. Retain only the
 * committed drawing in the unpublished pages already checked by panels(). */
_Static_assert(3*PIXELS*4+CAPACITY <= (PAGES-FIRST_PAGE)*4096,"saved drawing");
static u32 typing, pad_mode_before, had_mouse;

int positron(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    if (op==START) typing=0;
    if (op==REPORT && i==22 && n>=2) { put(data,typing); return 2; }
    if (typing && op==ACTION) return -1;
    if (op==PAUSE && (shown || typing)) {
        if (wake()) return 0;
        if (typing) {
            typing=0; shown=1;
            pad[0]=pad_mode_before;
            copy(scene,(u8 *)(front+PIXELS),bytes);
            repaint();
            if (had_mouse && !device[0]) extension(1);
        } else {
            pad_mode_before=pad[0];
            had_mouse=device[0]==1 || device[0]==2;
            dashboard(api,PAUSE,0,0,0);
            received=total=0;
            typing=1;
            color(0x071521); rect(0,0,960,520);
            color(PANEL); rect(204,126,552,282);
            color(BLUE); rect(204,126,552,2);
            label(228,155,BLUE,"P O S I T R O N   /   LOCAL INPUT");
            cells(228,185,3,WHITE,"LOCAL PAD",9);
            label(228,266,BLUE,"ESC   BACK TO DASHBOARD");
            label(228,292,SUB,"CTRL ALT DEL   LOCAL ONLY");
            label(228,355,SUB,"TEXT STAYS ON THIS MACHINE");
            api->type(0);
        }
        return 0;
    }
    int rc=dashboard(api,op,i,data,n);
    if (!rc && op==ACTION && i==11) copy((u8 *)(front+PIXELS),scene,bytes);
    return rc;
}
