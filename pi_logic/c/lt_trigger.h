/*
 * lt_trigger: the trigger engine, shared by the Pico firmware and the Pi.
 *
 * Samples are packed bytes, bit n = channel n. A trigger is a sequence of up
 * to LT_MAX_STAGES stages. Each stage is either
 *
 *   MATCH  a per-channel condition (levels and edges, see lt_parse_match),
 *          hit when the condition becomes true; or
 *   PULSE  a pulse on one channel at a given level, hit at the edge that ends
 *          the pulse when its width is in [min_width, max_width] (or, with
 *          outside set, when it is not: a glitch or a stuck line).
 *
 * A stage completes after count hits. The next stage then looks only at later
 * samples, and must complete within `within` samples of the previous stage or
 * the sequence starts again from stage 0. The trigger fires on the sample that
 * completes the last stage. A trigger with no stages fires on the first sample.
 *
 * Plain C99, no allocation, no hardware: tested on Linux, built into the
 * Pico firmware and loaded by Python through ctypes.
 */
#ifndef LT_TRIGGER_H
#define LT_TRIGGER_H

#include <stddef.h>
#include <stdint.h>

#define LT_MAX_STAGES 4

/* Where the hot loop lives: the Pico build puts it in RAM, away from flash cache misses. */
#if defined(LT_HOT_IN_RAM)
#define LT_HOT __attribute__((section(".time_critical.lt")))
#else
#define LT_HOT
#endif

enum { LT_MATCH = 0, LT_PULSE = 1 };

typedef struct {
    uint32_t kind;
    /* MATCH: on packed channel bits */
    uint32_t level_mask, level_value, rise_mask, fall_mask, edge_mask;
    /* PULSE */
    uint32_t channel, level, outside;
    uint32_t min_width, max_width;  /* samples; max_width 0 = no upper bound */
    /* both */
    uint32_t count;                 /* hits needed; 0 means 1 */
    uint32_t within;                /* samples after the previous stage; 0 = no limit */
} lt_stage;

typedef struct {
    uint32_t n;
    lt_stage stage[LT_MAX_STAGES];
} lt_trigger;

typedef struct {
    lt_trigger t;
    uint32_t stage;
    uint32_t hits;
    uint64_t index;        /* absolute index of the next sample fed */
    uint64_t stage_start;  /* where the previous stage completed */
    uint64_t pulse_start;
    uint64_t fired_at;
    uint8_t prev;
    uint8_t have_prev;
    uint8_t matched;       /* current stage's MATCH condition on the previous sample */
    uint8_t steady;        /* previous sample equalled the one before it */
    uint8_t in_pulse;
    uint8_t fired;
} lt_engine;

/*
 * Fill a MATCH stage from a spec, one character per channel, channel 0 first:
 * x any, 0 low, 1 high, r rising, f falling, e either edge (spaces and _ are
 * ignored). Returns 0, or -1 for a bad character or more than nch channels.
 * Count and within are left as they are.
 */
int lt_parse_match(const char *spec, int nch, lt_stage *stage);

/* Start (or restart) the engine; the first sample fed has index start_index. */
void lt_engine_reset(lt_engine *e, const lt_trigger *t, uint64_t start_index);

/*
 * Feed n consecutive samples. Returns 1 if the trigger fired; the firing
 * sample's absolute index is then in e->fired_at, and later samples in this
 * batch are not examined. After firing, feeding does nothing until a reset.
 */
int lt_engine_feed(lt_engine *e, const uint8_t *samples, size_t n);

#endif
