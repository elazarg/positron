/* The inner bytes are portable_keep.service.Frame, little endian. The
 * outer request number belongs to this workspace across all connections.
 * A new connection always starts with an empty response buffer. */
#include "mailbox.h"

static unsigned short_field(const u8 *p) { return p[0] | (p[1] << 8); }
static void put_short(u8 *p, unsigned n) {
    p[0] = n;
    p[1] = n >> 8;
}
static u64 attachment(const u8 *p) {
    u64 id = 0;
    for (unsigned i = 0; i < 8; ++i) id |= (u64)p[i] << (8 * i);
    return id;
}
static void clear(struct mailbox *m) {
    m->length = m->sent = m->received = m->expected = 0;
    m->resuming = 0;
}
static void withdraw(struct mailbox *m) {
    clear(m);
    unavailable(&m->owner);
    offer(&m->owner, 0, 0);
}
static void issue(struct mailbox *m, u8 op) {
    clear(m);
    if (!m->online || m->turn == ~0u || (op == 'R' && m->number == 65535)) {
        withdraw(m);
        return;
    }
    ++m->turn;
    u8 *p = m->request;
    p[0] = op;
    p[1] = p[2] = op != 'H';
    unsigned n = op == 'W' ? m->owner.snapshot.size : 0;
    put_short(p + 3, n);
    put_short(p + 5, op == 'R' ? ++m->number : 0);
    for (unsigned i = 0; i < 8; ++i) p[7 + i] = m->binding >> (8 * i);
    m->length = HEADER + n;
}
static void refresh(struct mailbox *m) {
    enum keep_state state = m->owner.state;
    if (state == IDLE) {
        m->binding = 0;
        issue(m, 'H');
    } else if (state == SELECTED || state == QUEUED || state == UNCERTAIN)
        issue(m, 'Q');
}
static int partial_write(const struct mailbox *m) {
    return m->owner.state == SENT && m->sent && m->sent < m->length && !m->received;
}
void link_event(struct mailbox *m, int online) {
    m->online = online;
    /* This is still the same immutable outbound request. Preserve its
     * cursor, never an incoming answer or a second chance at a page. */
    if (partial_write(m)) {
        m->resuming = 1;
        return;
    }
    withdraw(m);
    if (online) refresh(m);
}

int local_key(struct mailbox *m, unsigned scan, const struct note *draft) {
    struct keep *k = &m->owner;
    if (scan == 12 && select_store(k)) { /* F2 */
        if (!k->destination) {
            withdraw(m);
            m->changed = 0;
            refresh(m);
        }
    } else if (scan == 13 && !m->changed && confirm_copy(k, draft))
        issue(m, 'Q');
    else if (scan == 14)
        replace_worker(k, (struct worker){local_choice});
    else if (scan == 15 && !m->length) {
        offer(k, 0, 0);
        refresh(m);
    } else
        return 0;
    return 1;
}

static void advance(struct mailbox *m) {
    struct keep *k = &m->owner;
    /* An offer prepares only a header. A cut here still permits a fresh
     * query, even if the controller received the new length and turn. */
    if (k->state == QUEUED) {
        issue(m, 'W');
        return;
    }
    struct proposal p = propose(k);
    if (p.step == CHECK && accept(k, p)) issue(m, 'R');
}

static u8 outgoing(const struct mailbox *m, unsigned at) {
    return at < HEADER ? m->request[at] : (u8)m->owner.snapshot.text[at - HEADER];
}

/* The parent has authenticated the request. A checksum catches a
 * damaged or mixed prefix in the controller's assembly buffer. */
static int continuation(const struct mailbox *m, const u8 *p) {
    if (p[0] != 'N' || p[1] != 'E' || p[2] != 'X' || p[3] != 'T') return 0;
    unsigned crc = ~0u;
    for (unsigned i = 0; i < m->sent; ++i) {
        crc ^= outgoing(m, i);
        for (int j = 0; j < 8; ++j) crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0);
    }
    return ~crc == (short_field(p + 4) | short_field(p + 6) << 16);
}

static int pull(struct mailbox *m, u8 *out) {
    if (!m->sent && m->request[0] == 'W') {
        /* Ask the current worker. Record possible publication immediately
         * before handing out the first page, never on a status poll. */
        struct proposal p = propose(&m->owner);
        if (p.step != PUT || !accept(&m->owner, p)) return 0;
    }
    m->resuming = 0;
    for (unsigned i = 0; i < PAGE && m->sent < m->length; ++i) out[i] = outgoing(m, m->sent++);
    return 1;
}

/* Even the last page of W is only a possible effect. A receipt can
 * trigger a read but never finish the request. */
static int complete(struct mailbox *m) {
    struct keep *k = &m->owner;
    u8 op = m->request[0], *p = m->reply;
    unsigned n = short_field(p + 3), number = short_field(p + 5);
    u64 id = attachment(p + 7);
    if (*p == 'X' && !n && !number && p[1] == 1 && p[2] == 1) {
        m->changed = 1;
        withdraw(m);
        return 1;
    }
    /* A failed offer gives no authority. A failed write, including a
     * missing prefix, first needs a separate check of the attempt. */
    if (*p == 'O' && !id && !p[1] && !p[2] && !n && !number) {
        if (op == 'R' || (op == 'W' && k->state != SENT)) return 0;
        if (op != 'W' && m->sent != m->length) return 0;
        withdraw(m);
        if (op == 'W') refresh(m);
        return 1;
    }
    if (m->sent != m->length) return 0;
    clear(m);
    if (!id || p[1] != 1 || (op != 'H' && id != m->binding)) return 0;
    if ((op == 'H' || op == 'Q') && *p == 'O' && !n && !number && p[2] <= 1) {
        if (op == 'H') m->binding = id;
        m->changed = 0;
        offer(k, 1, p[2]);
        advance(m);
        return 1;
    }
    if (p[2] != k->revision) return 0;
    if (op == 'W' && *p == 'A' && !number && !n) {
        m->put_reported = 1;
        advance(m);
        return 1;
    }
    if (op != 'R' || number != m->number) return 0;
    if (*p == 'D') return read_back(k, 1, p[2], (const char *)p + HEADER, n);
    if (*p == 'U' && !n && !m->put_reported && k->state == READING && k->peer == k->destination) {
        /* This live service never called put. Invalidate every older
         * proposal and recheck the empty slot before sending a new frame. */
        k->state = QUEUED;
        offer(k, 0, 0);
        refresh(m);
        return 1;
    }
    if (*p != 'N' || n) return 0;
    m->put_reported = 1;
    unavailable(k);
    return 1;
}

static int push(struct mailbox *m, unsigned offset, const u8 *data) {
    if (offset != m->received) return 0;
    if (!offset) {
        m->expected = HEADER + short_field(data + 3);
        if (m->sent != m->length && m->expected != HEADER) return 0;
        if (m->expected > sizeof(m->reply)) return 0;
    }
    for (unsigned i = 0; i < BLOCK; ++i) {
        if (m->received < m->expected)
            m->reply[m->received++] = data[i];
        else if (data[i])
            return 0;
    }
    return m->received < m->expected || complete(m);
}

/* A poll returns only metadata. Pulls must advance in order and name
 * the original attachment before any confirmed bytes leave the editor. */
void exchange_page(struct mailbox *m, u32 turn, u32 pos, const u8 data[BLOCK], u8 out[FRAME]) {
    for (unsigned i = 0; i < FRAME; ++i) out[i] = 0;
    unsigned offset = 65535;
    int rejected = 0;
    if (!turn) {
        if (pos != 1) rejected = 1;
    } else if (!m->online || turn != m->turn || !m->length)
        rejected = 1;
    else if (pos >= PUSH) {
        if (!push(m, pos - PUSH, data)) {
            rejected = 1;
            withdraw(m);
        }
    } else if (pos != m->sent || pos >= m->length || m->received)
        rejected = 1;
    else if (m->request[0] == 'H' || attachment(data) == m->binding) {
        if (m->resuming && !continuation(m, data + 8)) {
            rejected = 1;
            withdraw(m);
            refresh(m);
        } else if (pull(m, out + BLOCK))
            offset = pos;
        else {
            rejected = 1;
            withdraw(m);
        }
    }
    out[0] = 'K';
    out[1] = 'R';
    out[2] = 'P';
    out[3] = '1';
    put_short(out + 4, m->turn);
    put_short(out + 6, m->turn >> 16);
    put_short(out + 8, m->length);
    put_short(out + 10, offset);
    put_short(out + 12, m->received);
    out[14] = m->owner.state;
    out[15] = rejected | (m->changed << 1);
    if (!turn && m->resuming) {
        out[15] |= 4;
        put_short(out + 12, m->sent);
    }
}
