/*
 * pi_logic front end for the Raspberry Pi Pico 2 (also builds for Pico W and Pico).
 *
 * One PIO state machine samples 8 consecutive GPIOs (default GP2-GP9) every
 * clkdiv system clocks. A DMA channel moves the samples, four per word, into
 * a ring (128 KB on the RP2040, 384 KB on the RP2350). When it reaches the
 * end, a second DMA channel writes the ring's start address back into the
 * first one's trigger register, so the ring is refilled forever with no CPU
 * involvement and no gaps (the joined 8-word PIO FIFO covers the restart).
 * An interrupt at the end of each lap counts laps, so the sample count since
 * start is exact. Nothing here uses the Pico W's wireless chip.
 *
 * The main loop reads command lines from USB and runs lt_session_poll, which
 * feeds new samples to the trigger engine. The engine skips runs of identical
 * samples quickly, so busy signals at high sample rates are what limit it;
 * when it falls more than a ring behind, the capture fails with an overrun
 * instead of returning bad data.
 */
#include <stdio.h>
#include <string.h>

#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/gpio.h"
#include "hardware/irq.h"
#include "hardware/pio.h"
#include "hardware/pwm.h"
#include "pico/stdio/driver.h"
#include "pico/stdio_usb.h"
#include "pico/stdlib.h"

#include "lt_capture.pio.h"
#include "lt_session.h"

#if PICO_RP2350
#define RING_BYTES (384 * 1024)   /* RP2350 has 520 KB of SRAM */
#define MAX_RATE_HZ 75000000u     /* 150 MHz / 2 */
#else
#define RING_BYTES (128 * 1024)   /* RP2040 has 264 KB */
#define MAX_RATE_HZ 25000000u     /* 125 MHz / 5: the M0+ can't search much faster */
#endif
/* GP23-25 and GP29 are taken by the wireless chip (Pico W) or power and LED (Pico, Pico 2). */
#define MAX_FIRST_PIN 15u

static uint8_t ring[RING_BYTES] __attribute__((aligned(4)));
static const uint8_t *ring_start = ring;

static struct {
    PIO pio;
    uint sm;
    uint offset;
    int data_ch;
    int ctrl_ch;
    volatile uint32_t laps;
    int running;
    uint64_t frozen_total;
} cap;

static void __isr dma_lap_irq(void)
{
    if (dma_hw->ints0 & (1u << cap.data_ch)) {
        dma_hw->ints0 = 1u << cap.data_ch;
        cap.laps++;
    }
}

static uint64_t read_total(void)
{
    uint32_t laps1, laps2, pend1, pend2, addr;
    do {
        laps1 = cap.laps;
        pend1 = (dma_hw->ints0 >> cap.data_ch) & 1u;
        addr = dma_hw->ch[cap.data_ch].write_addr;
        pend2 = (dma_hw->ints0 >> cap.data_ch) & 1u;
        laps2 = cap.laps;
    } while (laps1 != laps2 || pend1 != pend2);
    uint32_t pos = addr - (uint32_t)ring;
    if (pos >= RING_BYTES)
        pos = 0;
    return (uint64_t)(laps1 + pend1) * RING_BYTES + pos;
}

static void hw_stop(void *ctx)
{
    (void)ctx;
    if (!cap.running)
        return;
    pio_sm_set_enabled(cap.pio, cap.sm, false);
    /* Let the DMA drain whole words still in the FIFO. */
    for (int i = 0; i < 1000 && !pio_sm_is_rx_fifo_empty(cap.pio, cap.sm); i++)
        tight_loop_contents();
    cap.frozen_total = read_total();
    cap.running = 0;
    dma_channel_set_irq0_enabled(cap.data_ch, false);
    /* RP2040-E13: stop the chain before aborting, so the abort can't re-trigger it. */
    hw_write_masked(&dma_hw->ch[cap.data_ch].al1_ctrl,
                    (uint32_t)cap.data_ch << DMA_CH0_CTRL_TRIG_CHAIN_TO_LSB,
                    DMA_CH0_CTRL_TRIG_CHAIN_TO_BITS);
    dma_channel_abort(cap.data_ch);
    dma_channel_abort(cap.ctrl_ch);
    dma_hw->ints0 = 1u << cap.data_ch;
}

static int test_pin = -1;

static int usable_pin(uint32_t pin)
{
    return pin <= 22 || (pin >= 26 && pin <= 28);
}

static int hw_test_signal(void *ctx, uint32_t pin, uint32_t freq_hz, uint32_t duty_permille,
                          double *actual_hz)
{
    (void)ctx;
    if (!usable_pin(pin))
        return -1;
    if (freq_hz == 0) {
        if (test_pin == (int)pin) {
            pwm_set_enabled(pwm_gpio_to_slice_num(pin), false);
            gpio_init(pin);
            gpio_set_dir(pin, GPIO_IN);
            test_pin = -1;
        }
        *actual_hz = 0;
        return 0;
    }
    uint32_t sys = clock_get_hz(clk_sys);
    if (freq_hz > sys / 4)
        return -1;
    uint32_t total = sys / freq_hz;            /* clocks per period */
    uint32_t div = (total + 65535) / 65536;    /* whole divider so wrap fits 16 bits */
    if (div < 1)
        div = 1;
    if (div > 255)
        return -1;                             /* below about 8 Hz */
    uint32_t top = total / div;
    if (top < 2)
        return -1;
    if (test_pin >= 0 && test_pin != (int)pin)
        hw_test_signal(ctx, (uint32_t)test_pin, 0, 0, actual_hz);
    uint slice = pwm_gpio_to_slice_num(pin);
    pwm_config c = pwm_get_default_config();
    pwm_config_set_clkdiv_int(&c, div);
    pwm_config_set_wrap(&c, top - 1);
    pwm_init(slice, &c, false);
    pwm_set_gpio_level(pin, (top * duty_permille + 500) / 1000);
    gpio_set_function(pin, GPIO_FUNC_PWM);
    pwm_set_enabled(slice, true);
    test_pin = (int)pin;
    *actual_hz = (double)sys / div / top;
    return 0;
}

static void hw_setup_pins(void *ctx, uint32_t first_pin, uint32_t pull)
{
    (void)ctx;
    for (uint32_t p = first_pin; p < first_pin + 8; p++) {
        if ((int)p == test_pin)
            continue;   /* the PWM drives it; PIO still reads the pad */
        gpio_init(p);               /* SIO input; on the RP2350 also clears pad isolation */
        gpio_set_dir(p, GPIO_IN);
        gpio_set_input_enabled(p, true);
        gpio_set_pulls(p, pull == LT_PULL_UP, pull == LT_PULL_DOWN);
    }
}

static uint32_t hw_read_pins(void *ctx, uint32_t first_pin)
{
    (void)ctx;
    return (gpio_get_all() >> first_pin) & 0xFFu;
}

static void hw_start(void *ctx, uint32_t clkdiv, uint32_t first_pin)
{
    hw_stop(ctx);

    pio_sm_set_enabled(cap.pio, cap.sm, false);
    pio_sm_clear_fifos(cap.pio, cap.sm);
    pio_sm_config c = lt_capture_program_get_default_config(cap.offset);
    sm_config_set_in_pins(&c, first_pin);
    sm_config_set_in_shift(&c, true, true, 32);
    sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv_int_frac(&c, (uint16_t)clkdiv, 0);
    pio_sm_init(cap.pio, cap.sm, cap.offset, &c);
    pio_sm_set_consecutive_pindirs(cap.pio, cap.sm, first_pin, 8, false);

    dma_channel_config d = dma_channel_get_default_config(cap.data_ch);
    channel_config_set_transfer_data_size(&d, DMA_SIZE_32);
    channel_config_set_read_increment(&d, false);
    channel_config_set_write_increment(&d, true);
    channel_config_set_dreq(&d, pio_get_dreq(cap.pio, cap.sm, false));
    channel_config_set_chain_to(&d, cap.ctrl_ch);
    dma_channel_configure(cap.data_ch, &d, ring, &cap.pio->rxf[cap.sm], RING_BYTES / 4, false);

    dma_channel_config k = dma_channel_get_default_config(cap.ctrl_ch);
    channel_config_set_transfer_data_size(&k, DMA_SIZE_32);
    channel_config_set_read_increment(&k, false);
    channel_config_set_write_increment(&k, false);
    dma_channel_configure(cap.ctrl_ch, &k, &dma_hw->ch[cap.data_ch].al2_write_addr_trig,
                          &ring_start, 1, false);

    memset(ring, 0, sizeof ring);
    cap.laps = 0;
    dma_hw->ints0 = 1u << cap.data_ch;
    dma_channel_set_irq0_enabled(cap.data_ch, true);
    cap.running = 1;
    dma_channel_start(cap.data_ch);
    pio_sm_set_enabled(cap.pio, cap.sm, true);
}

static uint64_t hw_total(void *ctx)
{
    (void)ctx;
    return cap.running ? read_total() : cap.frozen_total;
}

static uint32_t hw_now_ms(void *ctx)
{
    (void)ctx;
    return to_ms_since_boot(get_absolute_time());
}

static void hw_write(void *ctx, const void *data, size_t n)
{
    (void)ctx;
    const char *p = data;
    while (n) {
        int chunk = n > 256 ? 256 : (int)n;
        stdio_usb.out_chars(p, chunk);
        p += chunk;
        n -= (size_t)chunk;
    }
}

int main(void)
{
    stdio_init_all();

    cap.pio = pio0;
    cap.sm = (uint)pio_claim_unused_sm(cap.pio, true);
    cap.offset = pio_add_program(cap.pio, &lt_capture_program);
    cap.data_ch = dma_claim_unused_channel(true);
    cap.ctrl_ch = dma_claim_unused_channel(true);
    irq_set_exclusive_handler(DMA_IRQ_0, dma_lap_irq);
    irq_set_enabled(DMA_IRQ_0, true);

    uint32_t sys_hz = clock_get_hz(clk_sys);
    static lt_hw hw;
    hw = (lt_hw){
        .start = hw_start, .stop = hw_stop, .setup_pins = hw_setup_pins, .read_pins = hw_read_pins,
        .test_signal = hw_test_signal, .total = hw_total, .now_ms = hw_now_ms,
        .write = hw_write, .ring = ring, .ring_len = RING_BYTES, .sys_hz = sys_hz,
        .min_clkdiv = (sys_hz + MAX_RATE_HZ - 1) / MAX_RATE_HZ,
        .max_first_pin = MAX_FIRST_PIN, .board = LT_BOARD, .ctx = NULL,
    };
    static lt_session session;
    lt_session_init(&session, &hw);

    static char line[2048];
    size_t used = 0;
    for (;;) {
        int c;
        while ((c = getchar_timeout_us(0)) != PICO_ERROR_TIMEOUT) {
            if (c == '\n' || c == '\r') {
                line[used] = '\0';
                if (used)
                    lt_session_handle(&session, line);
                used = 0;
            } else if (used < sizeof line - 1) {
                line[used++] = (char)c;
            }
        }
        lt_session_poll(&session);
    }
}
