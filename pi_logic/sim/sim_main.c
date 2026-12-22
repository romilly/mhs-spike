/*
 * lt_sim: the front-end firmware's session code on Linux, with a simulated
 * signal instead of PIO and DMA. It speaks the same protocol on stdin/stdout
 * as the Pico does over USB, so the Pi-side Python can be tested against it.
 *
 * One extra command sets the simulated signal:
 *   {"cmd":"sim","waves":[{"channel":0,"period":100,"high":50,"phase":0}],
 *    "pulses":[{"channel":1,"at":5000,"width":3}],"step":1000}
 * waves are square waves in samples; pulses invert a channel for width
 * samples from sample `at` (counted from the start of sampling); step is how
 * many samples the "DMA" writes between polls.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <unistd.h>

#include "cJSON.h"
#include "lt_session.h"

#define RING (384 * 1024)   /* as on the Pico 2 */
#define MAX_WAVES 8
#define MAX_PULSES 32
#define SYS_HZ 150000000u

typedef struct { uint32_t ch, period, high, phase; } wave;
typedef struct { uint32_t ch; uint64_t at, width; } pulse;

static uint8_t ring[RING];
static uint32_t sim_pull;   /* undriven channels read 1 with a pull-up, else 0 */
static struct { int pin; double freq, duty; } test_sig = {-1, 0, 0};
static uint32_t sim_first_pin = 2;
static struct {
    int running;
    uint64_t total;
    uint32_t clkdiv;
    uint32_t step;
    wave waves[MAX_WAVES];
    int nwaves;
    pulse pulses[MAX_PULSES];
    int npulses;
    double sim_ms;
} sim = {.step = 1000};

static uint8_t sample_at(uint64_t i)
{
    uint8_t driven = 0;
    for (int k = 0; k < sim.nwaves; k++)
        driven |= (uint8_t)(1u << sim.waves[k].ch);
    for (int k = 0; k < sim.npulses; k++)
        driven |= (uint8_t)(1u << sim.pulses[k].ch);
    int test_ch = test_sig.pin - (int)sim_first_pin;
    int test_on = test_sig.pin >= 0 && test_ch >= 0 && test_ch < 8;
    if (test_on)
        driven |= (uint8_t)(1u << test_ch);
    uint8_t v = sim_pull == LT_PULL_UP ? (uint8_t)~driven : 0;
    if (test_on && sim.clkdiv) {
        double t = (double)i * sim.clkdiv / SYS_HZ * test_sig.freq;
        if (t - (double)(uint64_t)t < test_sig.duty)
            v |= (uint8_t)(1u << test_ch);
    }
    for (int k = 0; k < sim.nwaves; k++) {
        const wave *w = &sim.waves[k];
        if (w->period && (i + w->phase) % w->period < w->high)
            v |= (uint8_t)(1u << w->ch);
    }
    for (int k = 0; k < sim.npulses; k++) {
        const pulse *p = &sim.pulses[k];
        if (i >= p->at && i < p->at + p->width)
            v ^= (uint8_t)(1u << p->ch);
    }
    return v;
}

static void hw_start(void *ctx, uint32_t clkdiv, uint32_t first_pin)
{
    (void)ctx; (void)first_pin;
    sim.running = 1;
    sim.total = 0;
    sim.clkdiv = clkdiv;
    memset(ring, 0, sizeof ring);
}

static void hw_setup_pins(void *ctx, uint32_t first_pin, uint32_t pull)
{
    (void)ctx;
    sim_first_pin = first_pin;
    sim_pull = pull;
}

static int hw_test_signal(void *ctx, uint32_t pin, uint32_t freq_hz, uint32_t duty_permille,
                          double *actual_hz)
{
    (void)ctx;
    if (pin > 28 || freq_hz > SYS_HZ / 4)
        return -1;
    if (freq_hz == 0) {
        if (test_sig.pin == (int)pin)
            test_sig.pin = -1;
        *actual_hz = 0;
        return 0;
    }
    test_sig.pin = (int)pin;
    test_sig.freq = freq_hz;
    test_sig.duty = duty_permille / 1000.0;
    *actual_hz = freq_hz;
    return 0;
}

static uint32_t hw_read_pins(void *ctx, uint32_t first_pin)
{
    (void)ctx; (void)first_pin;
    return sample_at(sim.total);
}

static void hw_stop(void *ctx)
{
    (void)ctx;
    sim.running = 0;
}

static uint64_t hw_total(void *ctx)
{
    (void)ctx;
    if (sim.running) {
        for (uint32_t k = 0; k < sim.step; k++) {
            ring[sim.total % RING] = sample_at(sim.total);
            sim.total++;
        }
        sim.sim_ms += sim.step * 1000.0 * sim.clkdiv / SYS_HZ;
    }
    return sim.total;
}

static uint32_t hw_now_ms(void *ctx)
{
    (void)ctx;
    return (uint32_t)sim.sim_ms;
}

static void hw_write(void *ctx, const void *data, size_t n)
{
    (void)ctx;
    const uint8_t *p = data;
    while (n) {
        ssize_t w = write(1, p, n);
        if (w <= 0)
            exit(1);
        p += w;
        n -= (size_t)w;
    }
}

static void say(const char *s)
{
    hw_write(NULL, s, strlen(s));
}

static void handle_sim(const char *line)
{
    cJSON *cmd = cJSON_Parse(line);
    const cJSON *waves = cJSON_GetObjectItemCaseSensitive(cmd, "waves");
    const cJSON *pulses = cJSON_GetObjectItemCaseSensitive(cmd, "pulses");
    const cJSON *step = cJSON_GetObjectItemCaseSensitive(cmd, "step");
    const cJSON *item;
    sim.nwaves = 0;
    sim.npulses = 0;
    cJSON_ArrayForEach(item, waves) {
        if (sim.nwaves == MAX_WAVES)
            break;
        wave *w = &sim.waves[sim.nwaves++];
        w->ch = (uint32_t)cJSON_GetNumberValue(cJSON_GetObjectItem(item, "channel")) & 7;
        w->period = (uint32_t)cJSON_GetNumberValue(cJSON_GetObjectItem(item, "period"));
        w->high = (uint32_t)cJSON_GetNumberValue(cJSON_GetObjectItem(item, "high"));
        const cJSON *ph = cJSON_GetObjectItem(item, "phase");
        w->phase = cJSON_IsNumber(ph) ? (uint32_t)ph->valuedouble : 0;
    }
    cJSON_ArrayForEach(item, pulses) {
        if (sim.npulses == MAX_PULSES)
            break;
        pulse *p = &sim.pulses[sim.npulses++];
        p->ch = (uint32_t)cJSON_GetNumberValue(cJSON_GetObjectItem(item, "channel")) & 7;
        p->at = (uint64_t)cJSON_GetNumberValue(cJSON_GetObjectItem(item, "at"));
        p->width = (uint64_t)cJSON_GetNumberValue(cJSON_GetObjectItem(item, "width"));
    }
    if (cJSON_IsNumber(step) && step->valuedouble >= 1)
        sim.step = (uint32_t)step->valuedouble;
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(cmd, "id");
    char reply[64];
    if (cJSON_IsNumber(id))
        snprintf(reply, sizeof reply, "{\"id\":%.0f,\"ok\":true}\n", id->valuedouble);
    else
        snprintf(reply, sizeof reply, "{\"ok\":true}\n");
    cJSON_Delete(cmd);
    say(reply);
}

int main(void)
{
    static lt_session session;
    static const lt_hw hw = {
        .start = hw_start, .stop = hw_stop, .setup_pins = hw_setup_pins, .read_pins = hw_read_pins,
        .test_signal = hw_test_signal, .total = hw_total, .now_ms = hw_now_ms,
        .write = hw_write, .ring = ring, .ring_len = RING, .sys_hz = SYS_HZ,
        .min_clkdiv = 2, .max_first_pin = 15, .board = "linux-sim", .ctx = NULL,
    };
    lt_session_init(&session, &hw);

    char line[4096];
    size_t used = 0;
    for (;;) {
        fd_set fds;
        FD_ZERO(&fds);
        FD_SET(0, &fds);
        struct timeval tv = {0, session.state == LT_IDLE ? 20000 : 0};
        if (select(1, &fds, NULL, NULL, &tv) > 0) {
            char buf[1024];
            ssize_t n = read(0, buf, sizeof buf);
            if (n <= 0)
                return 0;
            for (ssize_t i = 0; i < n; i++) {
                if (buf[i] == '\n') {
                    line[used] = '\0';
                    if (strstr(line, "\"cmd\":\"sim\""))
                        handle_sim(line);
                    else if (used)
                        lt_session_handle(&session, line);
                    used = 0;
                } else if (used < sizeof line - 1) {
                    line[used++] = buf[i];
                }
            }
        }
        if (session.state == LT_RUNNING)
            hw_total(NULL);   /* the simulated DMA keeps writing while running */
        lt_session_poll(&session);
    }
}
