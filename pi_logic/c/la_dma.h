/*
 * la_dma: BCM2837 (Pi Zero 2 W, Pi 3) DMA sampler.
 *
 * A chain of DMA control blocks copies the GPIO level register GPLEV0 into a
 * ring of 32-bit words, one word per sample, forever. Each sample is paced by
 * the PWM FIFO: a second control block per sample writes a dummy word into
 * the FIFO and waits on the PWM DREQ, so samples are taken at the PWM rate.
 * The last control block links back to the first, so the ring never stops
 * until la_dma_stop is called.
 *
 * Needs root, for /dev/mem and the VideoCore mailbox (/dev/vcio).
 */
#ifndef LA_DMA_H
#define LA_DMA_H

#include <stddef.h>
#include <stdint.h>

typedef struct la_dma la_dma;

/* PWM clock source is PLLD, 500 MHz on the BCM2837. */
#define LA_PLLD_HZ 500000000u

/*
 * Allocate uncached memory for n_samples and map the peripherals.
 * channel is the DMA channel (0-14) to use. On failure returns NULL and
 * writes a message into err.
 */
la_dma *la_dma_open(int channel, size_t n_samples, char *err, size_t errlen);

/* Zero the ring and start sampling at LA_PLLD_HZ / clk_div / range Hz. */
int la_dma_start(la_dma *d, uint32_t clk_div, uint32_t range);

/* Ring index the DMA will write next. Samples before it are complete. */
size_t la_dma_position(la_dma *d);

/* 1 while the DMA channel is active. */
int la_dma_running(la_dma *d);

/* Stop the DMA channel and the PWM pacing. */
void la_dma_stop(la_dma *d);

/* The ring of raw GPLEV0 words, readable while sampling. */
volatile uint32_t *la_dma_ring(la_dma *d);

size_t la_dma_ring_len(la_dma *d);

/* Stop, unmap and release everything. */
void la_dma_close(la_dma *d);

#endif
