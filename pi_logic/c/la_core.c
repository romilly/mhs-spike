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
