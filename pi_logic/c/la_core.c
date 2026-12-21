#include "la_core.h"

uint8_t la_pack_word(uint32_t word, const uint8_t *pins, int nch)
{
    uint8_t packed = 0;
    for (int ch = 0; ch < nch; ch++)
        packed |= (uint8_t)(((word >> pins[ch]) & 1u) << ch);
    return packed;
}

void la_pack(const volatile uint32_t *ring, size_t ring_len, size_t start,
             size_t count, const uint8_t *pins, int nch, uint8_t *out)
{
    size_t idx = start % ring_len;
    for (size_t i = 0; i < count; i++) {
        out[i] = la_pack_word(ring[idx], pins, nch);
        if (++idx == ring_len)
            idx = 0;
    }
}

int la_trigger_matches(const la_trigger *t, uint32_t prev, uint32_t cur)
{
    if ((cur & t->level_mask) != t->level_value)
        return 0;
    uint32_t rose = ~prev & cur;
    uint32_t fell = prev & ~cur;
    if ((rose & t->rise_mask) != t->rise_mask)
        return 0;
    if ((fell & t->fall_mask) != t->fall_mask)
        return 0;
    return 1;
}

long la_find_trigger(const volatile uint32_t *ring, size_t ring_len,
                     size_t start, size_t count, const uint8_t *pins, int nch,
                     const la_trigger *t, uint32_t prev, uint32_t *last)
{
    size_t idx = start % ring_len;
    long found = -1;
    for (size_t i = 0; i < count; i++) {
        uint32_t cur = la_pack_word(ring[idx], pins, nch);
        if (la_trigger_matches(t, prev, cur)) {
            found = (long)i;
            prev = cur;
            break;
        }
        prev = cur;
        if (++idx == ring_len)
            idx = 0;
    }
    if (last)
        *last = prev;
    return found;
}
