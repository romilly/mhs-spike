/*
 * lt_rle: run-length encoding for sending captures from the Pico to the Pi.
 *
 * The stream is a sequence of runs, each a sample byte followed by the run
 * length as an unsigned LEB128 varint (7 bits per byte, low bits first, top
 * bit set on all but the last byte). Runs are at least 1 sample long.
 */
#ifndef LT_RLE_H
#define LT_RLE_H

#include <stddef.h>
#include <stdint.h>

typedef void (*lt_emit_fn)(void *ctx, const uint8_t *bytes, size_t n);

/*
 * Encode count samples from a ring of ring_len bytes, starting at index start
 * and wrapping. Bytes go to emit (which may be NULL, to measure only).
 * Returns the number of encoded bytes.
 */
size_t lt_rle_encode(const uint8_t *ring, size_t ring_len, size_t start, size_t count,
                     lt_emit_fn emit, void *ctx);

/*
 * Decode into out (capacity cap samples). Returns the number of samples, or
 * (size_t)-1 if the stream is malformed or would overflow out.
 */
size_t lt_rle_decode(const uint8_t *in, size_t n, uint8_t *out, size_t cap);

#endif
