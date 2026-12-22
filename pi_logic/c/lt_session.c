#include "lt_session.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "cJSON.h"
#include "lt_rle.h"

#define PROTOCOL_VERSION 3
#define DEFAULT_CLKDIV_RATE 10000000u
#define DEFAULT_FIRST_PIN 2u

static const char *state_name(int st)
{
    switch (st) {
    case LT_RUNNING: return "running";
    case LT_ARMED: return "armed";
    case LT_TRIGGERED: return "triggered";
    default: return "idle";
    }
}

/* ---- output ---- */

static void send_line(lt_session *s, const char *fmt, ...)
{
    char buf[320];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf - 1, fmt, ap);
    va_end(ap);
    if (n < 0)
        return;
    if ((size_t)n > sizeof buf - 2)
        n = (int)sizeof buf - 2;
    buf[n++] = '\n';
    s->hw->write(s->hw->ctx, buf, (size_t)n);
}

/* `id` prefix for replies: `"id":7,` or empty. */
static void id_prefix(const cJSON *cmd, char *out, size_t len)
{
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(cmd, "id");
    if (cJSON_IsNumber(id))
        snprintf(out, len, "\"id\":%.0f,", id->valuedouble);
    else
        out[0] = '\0';
}

static void reply_error(lt_session *s, const char *id, const char *msg)
{
    send_line(s, "{%s\"ok\":false,\"error\":\"%s\"}", id, msg);
}

static double rate_hz(const lt_session *s)
{
    return (double)s->hw->sys_hz / (double)s->clkdiv;
}

uint32_t lt_session_max_window(const lt_session *s)
{
    size_t n = s->hw->ring_len;
    return (uint32_t)(n - n / 8);
}

void lt_session_init(lt_session *s, const lt_hw *hw)
{
    memset(s, 0, sizeof *s);
    s->hw = hw;
    s->state = LT_IDLE;
    s->first_pin = DEFAULT_FIRST_PIN;
    s->clkdiv = hw->sys_hz / DEFAULT_CLKDIV_RATE;
    if (s->clkdiv < hw->min_clkdiv)
        s->clkdiv = hw->min_clkdiv;
    if (s->clkdiv < 1)
        s->clkdiv = 1;
    s->cap_trigger = -1;
    /* Most of the ring per poll; USB is still serviced between polls. */
    s->max_scan = (uint32_t)(hw->ring_len / 4);
    s->pull = LT_PULL_NONE;
    hw->setup_pins(hw->ctx, s->first_pin, s->pull);
}

/* ---- helpers ---- */

static int get_u32(const cJSON *obj, const char *key, uint32_t dflt, uint32_t *out)
{
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(obj, key);
    if (!v || cJSON_IsNull(v)) {
        *out = dflt;
        return 0;
    }
    if (!cJSON_IsNumber(v) || v->valuedouble < 0 || v->valuedouble > 4294967295.0)
        return -1;
    *out = (uint32_t)v->valuedouble;
    return 0;
}

static int parse_stages(const cJSON *arr, lt_trigger *t, const char **err)
{
    memset(t, 0, sizeof *t);
    if (!arr || cJSON_IsNull(arr))
        return 0;
    if (!cJSON_IsArray(arr)) {
        *err = "stages must be a list";
        return -1;
    }
    int n = cJSON_GetArraySize(arr);
    if (n > LT_MAX_STAGES) {
        *err = "too many stages";
        return -1;
    }
    for (int i = 0; i < n; i++) {
        const cJSON *st = cJSON_GetArrayItem(arr, i);
        lt_stage *stage = &t->stage[i];
        const cJSON *m = cJSON_GetObjectItemCaseSensitive(st, "match");
        const cJSON *p = cJSON_GetObjectItemCaseSensitive(st, "pulse");
        if (cJSON_IsString(m)) {
            if (lt_parse_match(m->valuestring, 8, stage) != 0) {
                *err = "bad match spec";
                return -1;
            }
        } else if (cJSON_IsObject(p)) {
            uint32_t ch, level, mn, mx;
            if (get_u32(p, "channel", 0, &ch) || ch > 7 || get_u32(p, "level", 1, &level)
                || get_u32(p, "min", 0, &mn) || get_u32(p, "max", 0, &mx)) {
                *err = "bad pulse";
                return -1;
            }
            stage->kind = LT_PULSE;
            stage->channel = ch;
            stage->level = level ? 1 : 0;
            stage->min_width = mn;
            stage->max_width = mx;
            stage->outside = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(p, "outside"));
        } else {
            *err = "stage needs match or pulse";
            return -1;
        }
        if (get_u32(st, "count", 1, &stage->count) || get_u32(st, "within", 0, &stage->within)) {
            *err = "bad count or within";
            return -1;
        }
    }
    t->n = (uint32_t)n;
    return 0;
}

static void stop_sampling(lt_session *s)
{
    if (s->state != LT_IDLE)
        s->hw->stop(s->hw->ctx);
    s->state = LT_IDLE;
}

static void start_sampling(lt_session *s)
{
    s->hw->setup_pins(s->hw->ctx, s->first_pin, s->pull);
    s->hw->start(s->hw->ctx, s->clkdiv, s->first_pin);
    s->total = 0;
}

static void fail(lt_session *s, const char *reason)
{
    stop_sampling(s);
    snprintf(s->error, sizeof s->error, "%s", reason);
    send_line(s, "{\"event\":\"failed\",\"reason\":\"%s\"}", reason);
}

/* ---- commands ---- */

static void cmd_info(lt_session *s, const char *id)
{
    send_line(s, "{%s\"ok\":true,\"board\":\"%s\",\"version\":%d,\"channels\":8,"
                 "\"ring_samples\":%u,\"max_window\":%u,\"sys_hz\":%u,\"max_rate_hz\":%.3f,"
                 "\"max_first_pin\":%u}",
              id, s->hw->board, PROTOCOL_VERSION, (unsigned)s->hw->ring_len,
              (unsigned)lt_session_max_window(s), (unsigned)s->hw->sys_hz,
              (double)s->hw->sys_hz / s->hw->min_clkdiv, (unsigned)s->hw->max_first_pin);
}

static const char *pull_names[] = {"none", "up", "down"};

static void reply_config(lt_session *s, const char *id)
{
    send_line(s, "{%s\"ok\":true,\"rate_hz\":%.3f,\"clkdiv\":%u,\"first_pin\":%u,"
                 "\"pull\":\"%s\"}",
              id, rate_hz(s), (unsigned)s->clkdiv, (unsigned)s->first_pin,
              pull_names[s->pull]);
}

static void cmd_testsignal(lt_session *s, const cJSON *cmd, const char *id)
{
    uint32_t pin, freq;
    const cJSON *dj = cJSON_GetObjectItemCaseSensitive(cmd, "duty");
    double duty = cJSON_IsNumber(dj) ? dj->valuedouble : 0.5;
    if (get_u32(cmd, "pin", 0, &pin) || get_u32(cmd, "freq_hz", 1000, &freq)
        || duty <= 0.0 || duty >= 1.0) {
        reply_error(s, id, "bad pin, freq_hz or duty (0 < duty < 1)");
        return;
    }
    double actual = 0;
    if (s->hw->test_signal(s->hw->ctx, pin, freq, (uint32_t)(duty * 1000 + 0.5), &actual) != 0) {
        reply_error(s, id, "can't drive that pin or frequency");
        return;
    }
    if (freq == 0)
        send_line(s, "{%s\"ok\":true,\"pin\":%u,\"freq_hz\":0}", id, (unsigned)pin);
    else
        send_line(s, "{%s\"ok\":true,\"pin\":%u,\"freq_hz\":%.3f,\"duty\":%.3f}", id,
                  (unsigned)pin, actual, duty);
}

static void cmd_pins(lt_session *s, const char *id)
{
    uint32_t v = s->hw->read_pins(s->hw->ctx, s->first_pin) & 0xFFu;
    send_line(s, "{%s\"ok\":true,\"first_pin\":%u,\"pull\":\"%s\",\"levels\":%u}",
              id, (unsigned)s->first_pin, pull_names[s->pull], (unsigned)v);
}

static void cmd_configure(lt_session *s, const cJSON *cmd, const char *id)
{
    if (s->state != LT_IDLE) {
        reply_error(s, id, "stop first");
        return;
    }
    uint32_t rate, pin;
    if (get_u32(cmd, "rate_hz", 0, &rate) || get_u32(cmd, "first_pin", s->first_pin, &pin)) {
        reply_error(s, id, "bad rate_hz or first_pin");
        return;
    }
    if (pin > s->hw->max_first_pin) {
        reply_error(s, id, "first_pin too high: 8 consecutive GPIOs are needed");
        return;
    }
    uint32_t pull = s->pull;
    const cJSON *pj = cJSON_GetObjectItemCaseSensitive(cmd, "pull");
    if (pj && !cJSON_IsNull(pj)) {
        if (!cJSON_IsString(pj)) {
            reply_error(s, id, "pull must be none, up or down");
            return;
        }
        for (pull = 0; pull < 3 && strcmp(pj->valuestring, pull_names[pull]); pull++)
            ;
        if (pull == 3) {
            reply_error(s, id, "pull must be none, up or down");
            return;
        }
    }
    uint32_t div = s->clkdiv;
    if (rate) {
        div = (s->hw->sys_hz + rate / 2) / rate;
        if (div < s->hw->min_clkdiv) {
            reply_error(s, id, "rate_hz above the maximum");
            return;
        }
        if (div > 65535) {
            reply_error(s, id, "rate_hz below the minimum");
            return;
        }
    }
    s->clkdiv = div;
    s->first_pin = pin;
    s->pull = pull;
    s->hw->setup_pins(s->hw->ctx, s->first_pin, s->pull);
    reply_config(s, id);
}

static void cmd_arm(lt_session *s, const cJSON *cmd, const char *id)
{
    if (s->state == LT_ARMED || s->state == LT_TRIGGERED) {
        reply_error(s, id, "already armed; stop first");
        return;
    }
    uint32_t max = lt_session_max_window(s);
    uint32_t pre, post, timeout;
    if (get_u32(cmd, "pre", max / 10, &pre) || get_u32(cmd, "post", 0xFFFFFFFFu, &post)
        || get_u32(cmd, "timeout_ms", 0, &timeout)) {
        reply_error(s, id, "bad pre, post or timeout_ms");
        return;
    }
    if (pre >= max) {
        reply_error(s, id, "pre too large for the ring");
        return;
    }
    if (post == 0xFFFFFFFFu)
        post = max - pre - 1;
    if ((uint64_t)pre + post + 1 > max) {
        reply_error(s, id, "pre + post + 1 too large for the ring");
        return;
    }
    lt_trigger t;
    const char *err = NULL;
    if (parse_stages(cJSON_GetObjectItemCaseSensitive(cmd, "stages"), &t, &err) != 0) {
        reply_error(s, id, err);
        return;
    }
    stop_sampling(s);
    s->pre = pre;
    s->post = post;
    s->timeout_ms = timeout;
    s->error[0] = '\0';
    lt_engine_reset(&s->engine, &t, pre);
    s->scanned = pre;
    s->have_capture = 0;
    start_sampling(s);
    s->armed_ms = s->hw->now_ms(s->hw->ctx);
    s->state = LT_ARMED;
    send_line(s, "{%s\"ok\":true,\"state\":\"armed\",\"pre\":%u,\"post\":%u}", id,
              (unsigned)pre, (unsigned)post);
}

static void cmd_run(lt_session *s, const char *id)
{
    stop_sampling(s);
    s->error[0] = '\0';
    start_sampling(s);
    s->state = LT_RUNNING;
    send_line(s, "{%s\"ok\":true,\"state\":\"running\"}", id);
}

static void cmd_snapshot(lt_session *s, const cJSON *cmd, const char *id)
{
    if (s->state != LT_RUNNING) {
        reply_error(s, id, "snapshot needs run first");
        return;
    }
    uint32_t max = lt_session_max_window(s);
    uint32_t want;
    if (get_u32(cmd, "samples", max, &want) || want < 1 || want > max) {
        reply_error(s, id, "samples out of range");
        return;
    }
    s->hw->stop(s->hw->ctx);
    s->state = LT_IDLE;
    uint64_t total = s->hw->total(s->hw->ctx);
    if (want > total)
        want = (uint32_t)total;
    s->cap_start = total - want;
    s->cap_len = want;
    s->cap_trigger = -1;
    s->have_capture = 1;
    send_line(s, "{%s\"ok\":true,\"samples\":%u}", id, (unsigned)want);
}

static void cmd_status(lt_session *s, const char *id)
{
    if (s->state != LT_IDLE)
        s->total = s->hw->total(s->hw->ctx);
    send_line(s, "{%s\"ok\":true,\"state\":\"%s\",\"samples_seen\":%llu,\"scanned\":%llu,"
                 "\"stage\":%u,\"has_capture\":%s,\"error\":%s%s%s}",
              id, state_name(s->state), (unsigned long long)s->total,
              (unsigned long long)s->scanned, (unsigned)s->engine.stage,
              s->have_capture ? "true" : "false",
              s->error[0] ? "\"" : "", s->error[0] ? s->error : "null", s->error[0] ? "\"" : "");
}

static void emit_to_hw(void *ctx, const uint8_t *bytes, size_t n)
{
    const lt_hw *hw = ctx;
    hw->write(hw->ctx, bytes, n);
}

static void cmd_read(lt_session *s, const char *id)
{
    if (!s->have_capture) {
        reply_error(s, id, "no capture");
        return;
    }
    if (s->state != LT_IDLE) {
        reply_error(s, id, "stop first");
        return;
    }
    const lt_hw *hw = s->hw;
    size_t start = (size_t)(s->cap_start % hw->ring_len);
    size_t bytes = lt_rle_encode(hw->ring, hw->ring_len, start, s->cap_len, NULL, NULL);
    char trig[16];
    if (s->cap_trigger >= 0)
        snprintf(trig, sizeof trig, "%ld", (long)s->cap_trigger);
    else
        snprintf(trig, sizeof trig, "null");
    send_line(s, "{%s\"ok\":true,\"samples\":%u,\"trigger_index\":%s,\"rate_hz\":%.3f,"
                 "\"first_pin\":%u,\"encoding\":\"rle\",\"bytes\":%u}",
              id, (unsigned)s->cap_len, trig, rate_hz(s), (unsigned)s->first_pin,
              (unsigned)bytes);
    lt_rle_encode(hw->ring, hw->ring_len, start, s->cap_len, emit_to_hw, (void *)hw);
}

void lt_session_handle(lt_session *s, const char *line)
{
    cJSON *cmd = cJSON_Parse(line);
    char id[32];
    if (!cmd || !cJSON_IsObject(cmd)) {
        cJSON_Delete(cmd);
        reply_error(s, "", "expected a JSON object");
        return;
    }
    id_prefix(cmd, id, sizeof id);
    const cJSON *name = cJSON_GetObjectItemCaseSensitive(cmd, "cmd");
    const char *c = cJSON_IsString(name) ? name->valuestring : "";
    if (!strcmp(c, "info"))
        cmd_info(s, id);
    else if (!strcmp(c, "configure"))
        cmd_configure(s, cmd, id);
    else if (!strcmp(c, "arm"))
        cmd_arm(s, cmd, id);
    else if (!strcmp(c, "run"))
        cmd_run(s, id);
    else if (!strcmp(c, "snapshot"))
        cmd_snapshot(s, cmd, id);
    else if (!strcmp(c, "stop")) {
        stop_sampling(s);
        send_line(s, "{%s\"ok\":true,\"state\":\"idle\"}", id);
    } else if (!strcmp(c, "status"))
        cmd_status(s, id);
    else if (!strcmp(c, "read"))
        cmd_read(s, id);
    else if (!strcmp(c, "pins"))
        cmd_pins(s, id);
    else if (!strcmp(c, "testsignal"))
        cmd_testsignal(s, cmd, id);
    else
        reply_error(s, id, "unknown cmd");
    cJSON_Delete(cmd);
}

/* ---- polling ---- */

static void finish(lt_session *s)
{
    s->hw->stop(s->hw->ctx);
    s->state = LT_IDLE;
    uint64_t total = s->hw->total(s->hw->ctx);
    uint64_t first = s->trigger_at - s->pre;
    if (total - first > s->hw->ring_len) {
        fail(s, "overrun: capture window overwritten before sampling stopped");
        return;
    }
    s->cap_start = first;
    s->cap_len = s->pre + s->post + 1;
    s->cap_trigger = (int32_t)s->pre;
    s->have_capture = 1;
    send_line(s, "{\"event\":\"complete\",\"samples\":%u,\"trigger_index\":%u,"
                 "\"trigger_sample\":%llu,\"rate_hz\":%.3f}",
              (unsigned)s->cap_len, (unsigned)s->pre, (unsigned long long)s->trigger_at,
              rate_hz(s));
}

void lt_session_poll(lt_session *s)
{
    if (s->state != LT_ARMED && s->state != LT_TRIGGERED)
        return;
    const lt_hw *hw = s->hw;
    s->total = hw->total(hw->ctx);
    if (s->state == LT_ARMED) {
        if (s->total > s->scanned && s->total - s->scanned > hw->ring_len) {
            fail(s, "overrun: trigger search fell behind sampling; lower the rate or "
                    "simplify the trigger");
            return;
        }
        uint64_t end = s->total;
        if (end - s->scanned > s->max_scan && end > s->scanned)
            end = s->scanned + s->max_scan;
        while (s->scanned < end) {
            size_t idx = (size_t)(s->scanned % hw->ring_len);
            size_t n = (size_t)(end - s->scanned);
            if (n > hw->ring_len - idx)
                n = hw->ring_len - idx;
            if (lt_engine_feed(&s->engine, hw->ring + idx, n)) {
                s->trigger_at = s->engine.fired_at;
                s->scanned = s->trigger_at + 1;
                s->state = LT_TRIGGERED;
                break;
            }
            s->scanned += n;
        }
        if (s->state == LT_ARMED && s->timeout_ms
            && hw->now_ms(hw->ctx) - s->armed_ms > s->timeout_ms) {
            fail(s, "timeout: no trigger");
            return;
        }
    }
    if (s->state == LT_TRIGGERED && s->total >= s->trigger_at + s->post + 1)
        finish(s);
}
