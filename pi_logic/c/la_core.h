/*
 * la_core: hardware-independent parts of the logic analyzer.
 *
 * The DMA engine stores raw 32-bit GPLEV0 words (one per sample) in a ring.
 * These functions turn those words into packed samples, one byte per sample
 * with bit n holding channel n, for the trigger engine (lt_trigger.h). They
 * do not touch hardware, so they build and are tested on any Linux host.
 */
#ifndef LA_CORE_H
#define LA_CORE_H

#include <stddef.h>
#include <stdint.h>

#define LA_MAX_CHANNELS 8

/* Pack one raw GPIO word into channel bits using pins[0..nch-1]. */
uint8_t la_pack_word(uint32_t word, const uint8_t *pins, int nch);

/*
 * Pack count samples starting at ring index start, wrapping at ring_len,
 * into out[0..count-1].
 */
void la_pack(const volatile uint32_t *ring, size_t ring_len, size_t start,
             size_t count, const uint8_t *pins, int nch, uint8_t *out);

#endif
