#include "lt_trigger.h"

#include <string.h>

int lt_parse_match(const char *spec, int nch, lt_stage *s)
{
    s->kind = LT_MATCH;
    s->level_mask = s->level_value = s->rise_mask = s->fall_mask = s->edge_mask = 0;
    int ch = 0;
    for (const char *p = spec ? spec : ""; *p; p++) {
        char c = *p;
        if (c == ' ' || c == '_')
            continue;
        if (ch >= nch)
            return -1;
        uint32_t bit = 1u << ch;
        switch (c) {
        case 'x': case 'X': break;
        case '0': s->level_mask |= bit; break;
        case '1': s->level_mask |= bit; s->level_value |= bit; break;
        case 'r': case 'R': s->rise_mask |= bit; break;
        case 'f': case 'F': s->fall_mask |= bit; break;
        case 'e': case 'E': s->edge_mask |= bit; break;
        default: return -1;
        }
        ch++;
    }
    return 0;
}

LT_HOT static int match(const lt_stage *s, uint8_t prev, uint8_t cur)
{
    uint32_t rose = (uint8_t)(~prev & cur);
    uint32_t fell = (uint8_t)(prev & ~cur);
    uint32_t changed = prev ^ cur;
    return (cur & s->level_mask) == s->level_value
        && (rose & s->rise_mask) == s->rise_mask
        && (fell & s->fall_mask) == s->fall_mask
        && (changed & s->edge_mask) == s->edge_mask;
}

/* Begin waiting for stage k; `prev`/`cur` are the samples around the moment it starts. */
LT_HOT static void enter_stage(lt_engine *e, uint32_t k, uint8_t prev, uint8_t cur)
{
    const lt_stage *s = &e->t.stage[k];
    e->stage = k;
    e->hits = 0;
    e->in_pulse = 0;
    /* A condition already true must become false and true again. */
    e->matched = s->kind == LT_MATCH ? (uint8_t)match(s, prev, cur) : 0;
}

void lt_engine_reset(lt_engine *e, const lt_trigger *t, uint64_t start_index)
{
    memset(e, 0, sizeof *e);
    e->t = *t;
    if (e->t.n > LT_MAX_STAGES)
        e->t.n = LT_MAX_STAGES;
    e->index = start_index;
    e->stage_start = start_index;
}

LT_HOT static int hit(lt_engine *e, const lt_stage *s, uint8_t prev, uint8_t cur, uint64_t i)
{
    if (s->kind == LT_MATCH) {
        int m = match(s, prev, cur);
        int h = m && !e->matched;
        e->matched = (uint8_t)m;
        return h;
    }
    unsigned bit = (cur >> s->channel) & 1u;
    unsigned pbit = (prev >> s->channel) & 1u;
    unsigned level = s->level ? 1u : 0u;
    if (pbit != level && bit == level) {
        e->in_pulse = 1;
        e->pulse_start = i;
    } else if (pbit == level && bit != level && e->in_pulse) {
        uint64_t width = i - e->pulse_start;
        e->in_pulse = 0;
        int ok = width >= s->min_width && (s->max_width == 0 || width <= s->max_width);
        return s->outside ? !ok : ok;
    }
    return 0;
}

LT_HOT static int step(lt_engine *e, uint8_t prev, uint8_t cur, uint64_t i)
{
    const lt_stage *s = &e->t.stage[e->stage];
    if (e->stage > 0 && s->within && i - e->stage_start > s->within) {
        enter_stage(e, 0, prev, prev);
        s = &e->t.stage[0];
    }
    if (!hit(e, s, prev, cur, i))
        return 0;
    uint32_t need = s->count ? s->count : 1;
    if (++e->hits < need)
        return 0;
    if (e->stage + 1 >= e->t.n)
        return 1;
    e->stage_start = i;
    enter_stage(e, e->stage + 1, prev, cur);
    return 0;
}

typedef uint32_t __attribute__((may_alias)) word_alias;

/* Index of the first sample at or after j that differs from v (or n). */
LT_HOT static size_t skip_run(const uint8_t *s, size_t j, size_t n, uint8_t v)
{
    while (j < n && ((uintptr_t)(s + j) & 3u) && s[j] == v)
        j++;
    if (j < n && s[j] == v) {
        uint32_t rep = v * 0x01010101u;
        while (j + 16 <= n) {
            const word_alias *w = (const word_alias *)(s + j);
            if (w[0] != rep || w[1] != rep || w[2] != rep || w[3] != rep)
                break;
            j += 16;
        }
        while (j + 4 <= n && *(const word_alias *)(s + j) == rep)
            j += 4;
        while (j < n && s[j] == v)
            j++;
    }
    return j;
}

LT_HOT int lt_engine_feed(lt_engine *e, const uint8_t *samples, size_t n)
{
    if (e->fired)
        return 1;
    size_t k = 0;
    if (n && !e->have_prev) {
        uint8_t first = samples[0];
        e->have_prev = 1;
        e->prev = first;
        if (e->t.n == 0) {
            e->fired = 1;
            e->fired_at = e->index;
            e->index++;
            return 1;
        }
        /* The first sample has no predecessor: no edges, levels may hit. */
        if (step(e, first, first, e->index)) {
            e->fired = 1;
            e->fired_at = e->index;
            e->index++;
            return 1;
        }
        e->steady = 0;
        e->index++;
        k = 1;
    }
    uint8_t prev = e->prev;
    uint64_t base = e->index - k;
    for (; k < n; k++) {
        uint8_t cur = samples[k];
        if (cur == prev) {
            /* A repeated sample can only change state the first time. */
            if (e->steady) {
                k = skip_run(samples, k + 1, n, prev) - 1;
                continue;
            }
            e->steady = 1;
        } else {
            e->steady = 0;
        }
        if (step(e, prev, cur, base + k)) {
            e->fired = 1;
            e->fired_at = base + k;
            e->prev = cur;
            e->index = base + k + 1;
            return 1;
        }
        prev = cur;
    }
    e->prev = prev;
    e->index = base + n;
    return 0;
}
