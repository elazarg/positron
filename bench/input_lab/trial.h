/* Input experiment. The estimator gets anonymous scalar fields and reports.
 * No device identity or HID usage crosses this interface. */
#ifndef POSITRON_INPUT_TRIAL_H
#define POSITRON_INPUT_TRIAL_H
#include "../../gate/x86/boot.h"

enum { MAX_FIELDS = 80, MAX_PACKET = 64, MAX_SAMPLES = 8192 };
struct field {
    u16 bit;
    u8 width, relative, negative;
};
struct layout {
    struct field field[MAX_FIELDS];
    unsigned count, bytes, id;
};
enum stage { QUIET, EAST, SOUTH, PRESS, HOLD, WEST, NORTH, TARGET, PASSED, STOPPED };
enum reason { NONE, SILENT, SHORT, UNCLEAR, BAD_DIRECTION, WRONG_BUTTON, CHANGED, EXCESS };
struct score {
    int positive, negative, distance, changes;
};
struct record {
    struct score cue[5];
    int last;
};
struct motion {
    int x, y, down;
};
struct trial {
    struct layout layout;
    struct record records[MAX_FIELDS];
    enum stage stage;
    enum reason reason;
    unsigned samples[TARGET + 1], total;
    int axis[2], sign[2], button;
    struct score check[2];
    struct motion cursor;
    int armed, fresh, extra;
};
enum { BOUND_X = 230, BOUND_Y = 52, GOAL_X = 114, GOAL_Y = 10, GOAL_W = 92, GOAL_H = 36 };

void forget(struct trial *);
void refuse(struct trial *, enum reason);
void advance(struct trial *);
int feed(struct trial *, const u8 *, unsigned, struct motion *);
int boot_fields(struct layout *, unsigned);
int touch_fields(struct layout *, const u8 *, unsigned);
#endif
