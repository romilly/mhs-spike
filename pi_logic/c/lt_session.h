/*
 * lt_session: the front end's command protocol and capture state machine.
 *
 * Portable C over a small hardware interface (lt_hw), so the same code runs
 * in the Pico firmware and in the Linux simulator used by the tests.
 *
 * Protocol: the host sends one JSON object per line and gets one JSON line
 * back, with "ok": true or "ok": false plus "error". An "id" in a command is
 * echoed in its reply. Commands:
 *
 *   {"cmd":"info"}
 *   {"cmd":"configure","rate_hz":N,"first_pin":P,"pull":"none"|"up"|"down"}
 *   {"cmd":"pins"}                 read the 8 input pins now, bypassing PIO
 *   {"cmd":"testsignal","pin":0,"freq_hz":1000,"duty":0.5}
 *                                  drive a square wave on pin (freq_hz 0 = off)
 *   {"cmd":"arm","pre":N,"post":N,"timeout_ms":N,"stages":[...]}
 *       stages are in samples: {"match":"xr","count":1,"within":0} or
 *       {"pulse":{"channel":0,"level":1,"min":5,"max":20,"outside":false},...}
 *   {"cmd":"run"}                  sample continuously
 *   {"cmd":"snapshot","samples":N} stop and keep the latest N samples
 *   {"cmd":"stop"}
 *   {"cmd":"status"}
 *   {"cmd":"read"}
 *       reply line has "encoding":"rle" and "bytes":M, and is followed by M
 *       bytes of run-length-encoded samples (see lt_rle.h)
 *
 * Unsolicited lines: {"event":"complete",...} and {"event":"failed",...}.
 */
#ifndef LT_SESSION_H
#define LT_SESSION_H

#include <stddef.h>
#include <stdint.h>

#include "lt_trigger.h"

typedef struct {
    /* Start capturing 8 pins from first_pin into ring, one sample per clkdiv system clocks. */
    void (*start)(void *ctx, uint32_t clkdiv, uint32_t first_pin);
    void (*stop)(void *ctx);
    /* Make 8 pins from first_pin inputs with the given pull (LT_PULL_*). */
    void (*setup_pins)(void *ctx, uint32_t first_pin, uint32_t pull);
    /* Current levels of those 8 pins, bit n = first_pin + n. */
    uint32_t (*read_pins)(void *ctx, uint32_t first_pin);
    /*
     * Drive a square wave of freq_hz with duty_permille high time on pin, or
     * stop it (freq_hz 0). Returns 0 and the achieved frequency, or -1 if the
     * pin or frequency can't be used. While it runs, setup_pins leaves the
     * pin alone, so it may also be one of the capture pins.
     */
    int (*test_signal)(void *ctx, uint32_t pin, uint32_t freq_hz, uint32_t duty_permille,
                       double *actual_hz);
    /* Samples written to the ring since start. */
    uint64_t (*total)(void *ctx);
    uint32_t (*now_ms)(void *ctx);
    void (*write)(void *ctx, const void *data, size_t n);
    const uint8_t *ring;
    size_t ring_len;
    uint32_t sys_hz;
    uint32_t min_clkdiv;     /* fastest sampling allowed */
    uint32_t max_first_pin;  /* first_pin + 7 must be a usable GPIO */
    const char *board;
    void *ctx;
} lt_hw;

enum { LT_IDLE, LT_RUNNING, LT_ARMED, LT_TRIGGERED };
enum { LT_PULL_NONE, LT_PULL_UP, LT_PULL_DOWN };

typedef struct {
    const lt_hw *hw;
    int state;
    uint32_t clkdiv, first_pin, pull;
    uint32_t pre, post, timeout_ms, armed_ms;
    lt_engine engine;
    uint64_t total, scanned, trigger_at;
    int have_capture;
    uint64_t cap_start;
    uint32_t cap_len;
    int32_t cap_trigger;     /* -1: no trigger (snapshot) */
    uint32_t max_scan;       /* most samples scanned per poll */
    char error[96];
} lt_session;

void lt_session_init(lt_session *s, const lt_hw *hw);

/* Handle one command line (without the newline). */
void lt_session_handle(lt_session *s, const char *line);

/* Follow the ring and the trigger. Call as often as possible. */
void lt_session_poll(lt_session *s);

/* Largest pre + post + 1 the ring allows. */
uint32_t lt_session_max_window(const lt_session *s);

#endif
