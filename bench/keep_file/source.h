/* The two images recognize disjoint handoffs. A local application has
 * no slot, sequence, running payload, staging buffer or runtime services. */
#ifndef FILE_HANDOFF
#define FILE_HANDOFF struct ticket
#endif
#ifdef LOCAL_NOTE
#define LOCAL_MAGIC 0x314c434f4c534f50ULL /* POSLOCL1 */
static int allowed(const struct ticket *t) {
    return t->magic == LOCAL_MAGIC && !t->kind && t->slot == ~0u && !t->sequence &&
           !t->running && !t->work && !t->rt && !t->length && t->boot == NO_BOOT;
}
#else
static int allowed(const struct ticket *t) {
    return t->magic == TICKET_MAGIC && t->kind == TRIAL_BOOT && !t->slot && t->sequence == 3;
}
#endif
