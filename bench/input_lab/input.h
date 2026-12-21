#ifndef POSITRON_INPUT_H
#define POSITRON_INPUT_H
#include "driver.h"
#include "trial.h"

enum source { MENU, TOUCH, USB_RAW, SIMPLE, ABSOLUTE, SOURCES };
struct survey {
    unsigned found[SOURCES], candidates, incomplete, i2c;
};
struct packet {
    u8 data[MAX_PACKET];
    unsigned bytes;
};
struct session {
    struct survey survey;
    enum source source;
    const char *notice;
    struct trial trial;
};

void setup(struct services *, void *);
void inspect(struct survey *);
const char *begin(enum source, struct trial *);
int receive(struct packet *);
int detach(void);
int valid(void);
int render(struct system *, const struct session *, int);
#endif
