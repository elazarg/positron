#ifndef POSITRON_MEDIA_WORKER_H
#define POSITRON_MEDIA_WORKER_H

#include "desktop.h"

/* Call on each key. Set changed on edits or replacement, not caret motion.
 * The returned line lives until the next call. No media or service handles. */
const char *worker_step(const struct note *draft, unsigned scan, unsigned changed);

#endif
