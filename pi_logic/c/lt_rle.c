#include "lt_rle.h"

#include <string.h>

#define CHUNK 64

typedef struct {
    uint8_t buf[CHUNK];
    size_t used;
    size_t total;
    lt_emit_fn emit;
    void *ctx;
} out_buf;

static void put(out_buf *o, uint8_t b)
{
    o->total++;
    if (!o->emit)
        return;
    o->buf[o->used++] = b;
    if (o->used == CHUNK) {
        o->emit(o->ctx, o->buf, o->used);
        o->used = 0;
    }
}

static void put_run(out_buf *o, uint8_t value, size_t len)
{
    put(o, value);
    do {
        uint8_t b = len & 0x7F;
        len >>= 7;
        put(o, len ? (uint8_t)(b | 0x80) : b);
    } while (len);
}

size_t lt_rle_encode(const uint8_t *ring, size_t ring_len, size_t start, size_t count,
                     lt_emit_fn emit, void *ctx)
{
    out_buf o = {.used = 0, .total = 0, .emit = emit, .ctx = ctx};
    if (count == 0 || ring_len == 0)
        return 0;
    size_t idx = start % ring_len;
    uint8_t value = ring[idx];
    size_t run = 0;
    for (size_t i = 0; i < count; i++) {
        uint8_t v = ring[idx];
        if (v == value) {
            run++;
        } else {
            put_run(&o, value, run);
            value = v;
            run = 1;
        }
        if (++idx == ring_len)
            idx = 0;
    }
    put_run(&o, value, run);
    if (o.emit && o.used)
        o.emit(o.ctx, o.buf, o.used);
    return o.total;
}

size_t lt_rle_decode(const uint8_t *in, size_t n, uint8_t *out, size_t cap)
{
    size_t got = 0, i = 0;
    while (i < n) {
        uint8_t value = in[i++];
        uint64_t len = 0;
        int shift = 0;
        for (;;) {
            if (i >= n || shift > 35)
                return (size_t)-1;
            uint8_t b = in[i++];
            len |= (uint64_t)(b & 0x7F) << shift;
            shift += 7;
            if (!(b & 0x80))
                break;
        }
        if (len == 0 || len > cap - got)
            return (size_t)-1;
        memset(out + got, value, (size_t)len);
        got += (size_t)len;
    }
    return got;
}
