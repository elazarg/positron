/* Private protocol on the lab application's own handle. The observer sees
 * the transcript at the input boundary. The estimator has no observer API. */
#ifndef POSITRON_MONITOR_H
#define POSITRON_MONITOR_H
#include "driver.h"

enum { CHUNK = 80, FRAME = 106, NO_CUE = 10, LINKS = 6 };
struct stream {
    u32 id, size, idle;
    u8 cue, done;
    /* At most 8 windows of 8192 reports with length tags, plus metadata. */
    u8 data[8 * 8192 * 65 + 4096];
};
/* A separate parent can offer an additional link. It gets one encoded
 * page per request and can submit only the existing 16-byte control. */
typedef void (*pull_fn)(u32 trial, u32 offset, u8 frame[FRAME]);
struct companion {
    void (*power)(int on);
    void (*poll)(pull_fn, u8 command[16]);
    const char *label;
    int active, development, on_map, last_card;
    void (*repaint)(void), (*pump)(void);
    u32 map_reports, map_frames, max_batch, map_exit;
};
static const struct guid companion_id = {
    0x0e72d357, 0xebe9, 0x492c, {0x92, 0x4e, 0x32, 0x31, 0xae, 0x8e, 0x11, 0xda}};
enum source { MENU, TOUCH, USB_RAW, SIMPLE, ABSOLUTE, SOURCES };
enum { ROUTES = 16 };
struct route {
    struct guid id;
    const char *ownership;
    u32 index, revision, bus, matches, addresses, address, configuration, available, pci;
};
struct survey {
    struct route route[ROUTES];
    unsigned catalogs, partial, shown, found[SOURCES], candidates, incomplete, i2c;
    u8 links[LINKS];
};
static const struct guid i2c_id = {
    0xb60a3e6b, 0x18c4, 0x46e5, {0xa2, 0x9a, 0xc9, 0xa1, 0x06, 0x65, 0xa2, 0x8e}};
struct opened {
    void *agent, *controller;
    u32 attributes, count;
};
typedef u64 (*info_fn)(void *, const struct guid *, struct opened **, u64 *);
typedef u64 (*free_fn)(void *);
const char *owner(struct services *, void *, const struct guid *);
typedef const char *(*owner_fn)(struct services *, void *, const struct guid *);
void describe_i2c(struct services *, struct survey *);
struct screen;
struct observer {
    void (*inventory)(u8 counts[LINKS]);
    void (*encode)(const struct stream *, unsigned offset, u8 frame[FRAME]);
    const char *(*connect)(int);
    int (*exchange)(const struct stream *);
    struct companion *peer;
    int (*service)(const struct stream *);
    void (*details)(struct services *, struct survey *);
    owner_fn owner;
    const struct screen *(*surface)(u32 *, unsigned);
    void (*rect)(const struct screen *, u32, u32, u32, u32, u32);
    u32 (*label)(const struct screen *, u32, u32, u32, u32, const char *);
    u32 (*digits)(const struct screen *, u32, u32, u64);
    u32 (*min)(u32, u32);
};
/* A frame destination is smaller than the old 37 by 37 grid. Never
 * bind an earlier observer to a caller expecting the new callback. */
static const struct guid observer_id = {
    0x97b384bc, 0xe7bb, 0x4efb, {0x81, 0xf8, 0xdd, 0xf5, 0x79, 0x67, 0x39, 0xeb}};
#endif
