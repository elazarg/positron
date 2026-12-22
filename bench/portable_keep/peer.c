/* Dedicated QEMU UART, never part of the USB kit. The disposable host peer
 * supplies an ordered stream of type, store, revision, LE16 length, LE16 read number,
 * LE64 public attachment ID, bytes.
 * Service withdrawal is explicit. A lost frame boundary ends the trial. */
#include "preview.h"

enum { PORT = 0x2e8, HEADER = 15, STORE = 1, GRACE = 300 };
struct keep request_copy = {.worker = {local_choice}};
static unsigned char rx[HEADER + MAX_TEXT], tx[HEADER + MAX_TEXT];
static unsigned long long binding;
int folder_changed;
static unsigned received, sent, length, grace, replaced, refused, read_number;

static unsigned char input(unsigned short port) {
    unsigned char data;
    __asm__ volatile("inb %1,%0" : "=a"(data) : "Nd"(port));
    return data;
}

static void output(unsigned short port, unsigned char data) {
    __asm__ volatile("outb %0,%1" : : "a"(data), "Nd"(port));
}

static void send(char type) {
    const struct keep *k = &request_copy;
    unsigned n = type == 'W' ? k->snapshot.size : 0;
    if (type == 'R') ++read_number;
    tx[0] = type;
    tx[1] = k->destination;
    if (type == 'H') binding = 0;
    tx[2] = type == 'H' ? 0 : k->revision;
    tx[3] = n;
    tx[4] = n >> 8;
    tx[5] = type == 'R' ? read_number : 0;
    tx[6] = type == 'R' ? read_number >> 8 : 0;
    for (unsigned i = 0; i < 8; ++i)
        tx[7 + i] = binding >> (8 * i);
    for (unsigned i = 0; i < n; ++i)
        tx[HEADER + i] = k->snapshot.text[i];
    sent = 0;
    length = HEADER + n;
    grace = GRACE;
}

const char *worker_status(void) {
    if (refused) return "Worker replaced    /    Stale proposal refused";
    return replaced ? "Worker replaced" : "F4  Replace worker";
}

unsigned copy_key(const struct desktop *d, unsigned scan) {
    struct keep *k = &request_copy;
    if (d->view != NOTE) return UNCHANGED;
    if (scan == 12 && select_store(k)) { /* F2 */
        if (!k->destination) {
            folder_changed = 0;
            offer(k, 0, 0);
            send('H');
        }
        return REDRAW;
    }
    if (scan == 15 && sent == length && k->state == IDLE) {
        offer(k, 0, 0);
        send('H');
        return REDRAW;
    }
    if (scan == 15 && sent == length && (k->state == QUEUED || k->state == UNCERTAIN)) {
        send('Q'); /* F5 refreshes availability. It never resets the attempt. */
        return REDRAW;
    }
    if (scan == 13 && !folder_changed && confirm_copy(k, &d->draft)) {
        send('Q');
        return REDRAW;
    }
    if (scan != 14) return UNCHANGED;
    /* Fault injection. Delay an actual proposal through replacement, then
     * deliver it before the successor gets a turn on the same observation. */
    struct proposal old = propose(k);
    replace_worker(k, (struct worker){local_choice});
    replaced = 1;
    if (old.step != KEEP_WAIT && !accept(k, old)) refused = 1;
    grace = 0;
    return REDRAW;
}

static unsigned receive(unsigned n) {
    struct keep *k = &request_copy;
    unsigned number = rx[5] | rx[6] << 8;
    unsigned long long id = 0;
    for (unsigned i = 0; i < 8; ++i)
        id |= (unsigned long long)rx[7 + i] << (8 * i);
    if (rx[0] == 'X' && !n && !number) {
        folder_changed = 1;
        offer(k, 0, 0);
    } else if (rx[0] == 'O' && !n && !number) {
        int available = rx[1] == STORE && id;
        if (!k->destination && available) binding = id;
        folder_changed = available && id != binding;
        offer(k, available && !folder_changed ? STORE : 0, rx[2]);
        grace = 0;
    } else if (!binding || id != binding) {
        return UNCHANGED;
    } else if (rx[0] == 'A' && !n && !number && rx[1] == STORE && rx[2] == k->revision &&
               k->state == SENT && sent == length) {
        grace = 0; /* A receipt permits an early check. It cannot verify data. */
    } else if (rx[1] == STORE && rx[2] == k->revision && k->state == READING &&
               number == read_number && sent == length) {
        if (rx[0] == 'D') return read_back(k, STORE, rx[2], (const char *)rx + HEADER, n);
        if (rx[0] != 'N' || n) return UNCHANGED;
        unavailable(k);
    } else
        return UNCHANGED;
    return REDRAW;
}

unsigned copy_tick(void) {
    static int started, failed;
    if (failed) return UNCHANGED;
    if (!started) {
        output(PORT + 3, 3);
        output(PORT + 2, 7);
        started = 1;
        send('H');
    }
    struct keep *k = &request_copy;
    unsigned change = UNCHANGED;
    for (unsigned i = 0; i < 128 && (input(PORT + 5) & 1); ++i) {
        rx[received++] = input(PORT);
        if (received < HEADER) continue;
        unsigned n = rx[3] | rx[4] << 8;
        if (n > MAX_TEXT) {
            failed = 1;
            unavailable(k);
            offer(k, 0, 0);
            return REDRAW;
        }
        if (received == HEADER + n) {
            received = 0;
            change |= receive(n);
        }
    }
    if (sent < length) {
        for (unsigned i = 0; i < 128 && sent < length && (input(PORT + 5) & 32); ++i)
            output(PORT, tx[sent++]);
        return change;
    }
    if (grace && --grace) return change;
    if (k->state == READING) {
        unavailable(k);
        return REDRAW;
    }
    if (read_number == 65535 || !k->peer ||
        (k->state != QUEUED && k->state != SENT && k->state != UNCERTAIN))
        return change;
    struct proposal step = propose(k);
    if (accept(k, step)) {
        send(step.step == PUT ? 'W' : 'R');
        return REDRAW;
    }
    return change;
}
