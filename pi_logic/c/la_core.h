/*
 * la_core: hardware-independent parts of the logic analyzer.
 *
 * The DMA engine stores raw 32-bit GPLEV0 words (one per sample) in a ring.
 * These functions turn those words into packed samples, one byte per sample
 * with bit n holding channel n, and search for trigger conditions. They do
 * not touch hardware, so they build and are tested on any Linux host.
 */
#ifndef LA_CORE_H
#define LA_CORE_H

#include <stddef.h>
#include <stdint.h>

#define LA_MAX_CHANNELS 8

/*
 * A trigger fires on the first sample where:
 *   (cur & level_mask) == level_value
 *   and every channel in rise_mask went 0 -> 1 since the previous sample
 *   and every channel in fall_mask went 1 -> 0 since the previous sample.
 * All masks are in packed channel bits. A zeroed trigger fires immediately.
 */
typedef struct {
    uint32_t level_mask;
    uint32_t level_value;
    uint32_t rise_mask;
    uint32_t fall_mask;
} la_trigger;

/* Pack one raw GPIO word into channel bits using pins[0..nch-1]. */
uint8_t la_pack_word(uint32_t word, const uint8_t *pins, int nch);

/*
 * Pack count samples starting at ring index start, wrapping at ring_len,
 * into out[0..count-1].
 */
void la_pack(const volatile uint32_t *ring, size_t ring_len, size_t start,
             size_t count, const uint8_t *pins, int nch, uint8_t *out);

/* Return 1 if packed sample cur, preceded by prev, satisfies the trigger. */
int la_trigger_matches(const la_trigger *t, uint32_t prev, uint32_t cur);

/*
 * Search count samples starting at ring index start (wrapping). prev is the
 * packed sample just before start. Returns the offset from start of the first
 * matching sample, or -1. If last is not NULL it receives the packed value of
 * the last sample examined (prev when count is 0), so a caller can resume.
 */
long la_find_trigger(const volatile uint32_t *ring, size_t ring_len,
                     size_t start, size_t count, const uint8_t *pins, int nch,
                     const la_trigger *t, uint32_t prev, uint32_t *last);

#endif
