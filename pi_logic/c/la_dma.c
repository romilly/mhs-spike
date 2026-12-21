#include "la_dma.h"

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

/* ---- Peripheral layout (offsets from the peripheral base) ---- */

#define BUS_PERI_BASE   0x7E000000u
#define DMA_OFFSET      0x00007000u
#define CLK_OFFSET      0x00101000u
#define GPIO_OFFSET     0x00200000u
#define PWM_OFFSET      0x0020C000u
#define PAGE            4096u

/* DMA channel registers, word offsets */
#define DMA_CS          (0x00 / 4)
#define DMA_CONBLK_AD   (0x04 / 4)
#define DMA_DEBUG       (0x20 / 4)
#define DMA_ENABLE_REG  (0xFF0 / 4) /* in the DMA page, not per channel */

#define DMA_CS_ACTIVE   (1u << 0)
#define DMA_CS_END      (1u << 1)
#define DMA_CS_INT      (1u << 2)
#define DMA_CS_PRIORITY(x)       (((x) & 0xFu) << 16)
#define DMA_CS_PANIC_PRIORITY(x) (((x) & 0xFu) << 20)
#define DMA_CS_WAIT_WRITES       (1u << 28)
#define DMA_CS_RESET    (1u << 31)

#define DMA_TI_WAIT_RESP  (1u << 3)
#define DMA_TI_DEST_DREQ  (1u << 6)
#define DMA_TI_PERMAP(x)  (((x) & 0x1Fu) << 16)
#define DMA_TI_NO_WIDE    (1u << 26)
#define DREQ_PWM          5u

/* PWM registers, word offsets */
#define PWM_CTL   (0x00 / 4)
#define PWM_STA   (0x04 / 4)
#define PWM_DMAC  (0x08 / 4)
#define PWM_RNG1  (0x10 / 4)
#define PWM_FIF1_BUS (BUS_PERI_BASE + PWM_OFFSET + 0x18)

#define PWM_CTL_PWEN1 (1u << 0)
#define PWM_CTL_MODE1 (1u << 1)
#define PWM_CTL_USEF1 (1u << 5)
#define PWM_CTL_CLRF1 (1u << 6)
#define PWM_DMAC_ENAB (1u << 31)
#define PWM_DMAC_PANIC(x) (((x) & 0xFFu) << 8)
#define PWM_DMAC_DREQ(x)  ((x) & 0xFFu)

/* Clock manager, word offsets */
#define CM_PWMCTL (0xA0 / 4)
#define CM_PWMDIV (0xA4 / 4)
#define CM_PASSWD (0x5Au << 24)
#define CM_ENAB   (1u << 4)
#define CM_KILL   (1u << 5)
#define CM_BUSY   (1u << 7)
#define CM_SRC_PLLD 6u

#define GPLEV0_BUS (BUS_PERI_BASE + GPIO_OFFSET + 0x34)

/* ---- VideoCore mailbox, for uncached memory the DMA can see ---- */

#define MBOX_IOCTL _IOWR(100, 0, char *)
#define MEM_FLAG_DIRECT 0x04u   /* 0xC0000000 bus alias: uncached */
#define BUS_TO_PHYS(x) ((x) & ~0xC0000000u)

typedef struct {
    uint32_t ti, source_ad, dest_ad, txfr_len, stride, nextconbk, pad[2];
} dma_cb;

struct la_dma {
    int channel;
    size_t n;
    int mbox_fd;
    int mem_fd;
    uint32_t mem_handle;
    uint32_t mem_bus;
    size_t mem_size;
    uint8_t *mem_virt;
    dma_cb *cbs;
    volatile uint32_t *ring;
    volatile uint32_t *dma_page;
    volatile uint32_t *dma_reg;
    volatile uint32_t *pwm;
    volatile uint32_t *clk;
    size_t last_pos;
};

static void set_err(char *err, size_t len, const char *fmt, ...)
{
    if (!err || !len)
        return;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(err, len, fmt, ap);
    va_end(ap);
}

static int mbox_property(int fd, uint32_t *buf)
{
    return ioctl(fd, MBOX_IOCTL, buf);
}

static uint32_t mbox_call1(int fd, uint32_t tag, uint32_t arg)
{
    uint32_t p[8] = {0};
    int i = 1;
    p[i++] = 0;      /* request */
    p[i++] = tag;
    p[i++] = 4;      /* buffer size */
    p[i++] = 4;      /* request size */
    p[i++] = arg;
    p[i++] = 0;      /* end tag */
    p[0] = (uint32_t)i * 4;
    if (mbox_property(fd, p) < 0)
        return 0;
    return p[5];
}

static uint32_t mbox_alloc(int fd, uint32_t size, uint32_t align, uint32_t flags)
{
    uint32_t p[12] = {0};
    int i = 1;
    p[i++] = 0;
    p[i++] = 0x3000c; /* allocate memory */
    p[i++] = 12;
    p[i++] = 12;
    p[i++] = size;
    p[i++] = align;
    p[i++] = flags;
    p[i++] = 0;
    p[0] = (uint32_t)i * 4;
    if (mbox_property(fd, p) < 0)
        return 0;
    return p[5];
}

#define mbox_lock(fd, h)    mbox_call1(fd, 0x3000d, h)
#define mbox_unlock(fd, h)  mbox_call1(fd, 0x3000e, h)
#define mbox_release(fd, h) mbox_call1(fd, 0x3000f, h)

static uint32_t read_be32(const uint8_t *b)
{
    return ((uint32_t)b[0] << 24) | ((uint32_t)b[1] << 16) | ((uint32_t)b[2] << 8) | b[3];
}

/* Physical peripheral base from the device tree; 0x3F000000 on the BCM2837. */
static uint32_t peripheral_base(void)
{
    uint32_t base = 0x3F000000u;
    FILE *f = fopen("/proc/device-tree/soc/ranges", "rb");
    if (!f)
        return base;
    uint8_t buf[12];
    size_t got = fread(buf, 1, sizeof buf, f);
    fclose(f);
    if (got >= 8) {
        uint32_t b = read_be32(buf + 4);
        if (b == 0 && got >= 12)
            b = read_be32(buf + 8);
        if (b)
            base = b;
    }
    return base;
}

static volatile uint32_t *map_phys(int fd, uint32_t phys, size_t size)
{
    void *p = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)phys);
    return p == MAP_FAILED ? NULL : (volatile uint32_t *)p;
}

static void dma_reset(la_dma *d)
{
    d->dma_reg[DMA_CS] = 0;            /* clear ACTIVE: pause */
    usleep(100);
    d->dma_reg[DMA_CS] = DMA_CS_RESET;
    usleep(100);
    d->dma_reg[DMA_CS] = DMA_CS_INT | DMA_CS_END;
    d->dma_reg[DMA_DEBUG] = 7;         /* clear error flags */
}

static void pwm_stop(la_dma *d)
{
    d->pwm[PWM_CTL] = 0;
    usleep(10);
    d->pwm[PWM_DMAC] = 0;
    d->clk[CM_PWMCTL] = CM_PASSWD | CM_KILL;
    for (int i = 0; i < 1000 && (d->clk[CM_PWMCTL] & CM_BUSY); i++)
        usleep(10);
}

static void pwm_start(la_dma *d, uint32_t clk_div, uint32_t range)
{
    pwm_stop(d);
    d->clk[CM_PWMDIV] = CM_PASSWD | ((clk_div & 0xFFFu) << 12);
    usleep(10);
    d->clk[CM_PWMCTL] = CM_PASSWD | CM_SRC_PLLD;
    usleep(10);
    d->clk[CM_PWMCTL] = CM_PASSWD | CM_SRC_PLLD | CM_ENAB;
    usleep(10);

    d->pwm[PWM_STA] = 0xFFFFFFFFu;     /* clear status flags */
    usleep(10);
    d->pwm[PWM_RNG1] = range;          /* PWM clocks per FIFO word, so per sample */
    usleep(10);
    d->pwm[PWM_DMAC] = PWM_DMAC_ENAB | PWM_DMAC_PANIC(15) | PWM_DMAC_DREQ(15);
    usleep(10);
    d->pwm[PWM_CTL] = PWM_CTL_CLRF1;
    usleep(10);
    d->pwm[PWM_CTL] = PWM_CTL_USEF1 | PWM_CTL_MODE1 | PWM_CTL_PWEN1;
    usleep(10);
}

static void build_chain(la_dma *d)
{
    size_t cb_bytes = 2 * d->n * sizeof(dma_cb);
    uint32_t cb_bus = d->mem_bus;
    uint32_t ring_bus = d->mem_bus + (uint32_t)cb_bytes;
    uint32_t pace_bus = ring_bus + (uint32_t)(d->n * sizeof(uint32_t));

    for (size_t i = 0; i < d->n; i++) {
        dma_cb *pace = &d->cbs[2 * i];
        dma_cb *read = &d->cbs[2 * i + 1];
        uint32_t next = (i + 1 == d->n) ? cb_bus : cb_bus + (uint32_t)((2 * i + 2) * sizeof(dma_cb));

        memset(pace, 0, sizeof *pace);
        pace->ti = DMA_TI_DEST_DREQ | DMA_TI_PERMAP(DREQ_PWM) | DMA_TI_WAIT_RESP | DMA_TI_NO_WIDE;
        pace->source_ad = pace_bus;
        pace->dest_ad = PWM_FIF1_BUS;
        pace->txfr_len = 4;
        pace->nextconbk = cb_bus + (uint32_t)((2 * i + 1) * sizeof(dma_cb));

        memset(read, 0, sizeof *read);
        read->ti = DMA_TI_WAIT_RESP | DMA_TI_NO_WIDE;
        read->source_ad = GPLEV0_BUS;
        read->dest_ad = ring_bus + (uint32_t)(i * sizeof(uint32_t));
        read->txfr_len = 4;
        read->nextconbk = next;
    }
}

la_dma *la_dma_open(int channel, size_t n_samples, char *err, size_t errlen)
{
    if (channel < 0 || channel > 14) {
        set_err(err, errlen, "DMA channel must be 0-14, got %d", channel);
        return NULL;
    }
    if (n_samples < 16) {
        set_err(err, errlen, "need at least 16 samples, got %zu", n_samples);
        return NULL;
    }
    la_dma *d = calloc(1, sizeof *d);
    if (!d) {
        set_err(err, errlen, "out of memory");
        return NULL;
    }
    d->channel = channel;
    d->n = n_samples;
    d->mbox_fd = -1;

    d->mem_fd = open("/dev/mem", O_RDWR | O_SYNC);
    if (d->mem_fd < 0) {
        set_err(err, errlen, "open /dev/mem: %s (run as root)", strerror(errno));
        goto fail;
    }
    d->mbox_fd = open("/dev/vcio", 0);
    if (d->mbox_fd < 0) {
        set_err(err, errlen, "open /dev/vcio: %s", strerror(errno));
        goto fail;
    }

    uint32_t base = peripheral_base();
    d->dma_page = map_phys(d->mem_fd, base + DMA_OFFSET, PAGE);
    d->pwm = map_phys(d->mem_fd, base + PWM_OFFSET, PAGE);
    d->clk = map_phys(d->mem_fd, base + CLK_OFFSET, PAGE);
    if (!d->dma_page || !d->pwm || !d->clk) {
        set_err(err, errlen, "mmap peripherals at 0x%08x: %s", base, strerror(errno));
        goto fail;
    }
    d->dma_reg = d->dma_page + channel * (0x100 / 4);

    /* A crashed earlier run may have left this channel running. */
    dma_reset(d);

    size_t bytes = 2 * n_samples * sizeof(dma_cb) + (n_samples + 1) * sizeof(uint32_t);
    d->mem_size = (bytes + PAGE - 1) & ~(size_t)(PAGE - 1);
    d->mem_handle = mbox_alloc(d->mbox_fd, (uint32_t)d->mem_size, PAGE, MEM_FLAG_DIRECT);
    if (!d->mem_handle) {
        set_err(err, errlen, "mailbox could not allocate %zu bytes (try a smaller buffer or more gpu_mem)",
                d->mem_size);
        goto fail;
    }
    d->mem_bus = mbox_lock(d->mbox_fd, d->mem_handle);
    if (!d->mem_bus) {
        set_err(err, errlen, "mailbox could not lock memory");
        goto fail;
    }
    void *virt = mmap(NULL, d->mem_size, PROT_READ | PROT_WRITE, MAP_SHARED, d->mem_fd,
                      (off_t)BUS_TO_PHYS(d->mem_bus));
    if (virt == MAP_FAILED) {
        set_err(err, errlen, "mmap DMA memory: %s", strerror(errno));
        goto fail;
    }
    d->mem_virt = virt;
    d->cbs = (dma_cb *)d->mem_virt;
    d->ring = (volatile uint32_t *)(d->mem_virt + 2 * n_samples * sizeof(dma_cb));
    d->ring[n_samples] = 0; /* pace word */

    build_chain(d);
    return d;

fail:
    la_dma_close(d);
    return NULL;
}

int la_dma_start(la_dma *d, uint32_t clk_div, uint32_t range)
{
    if (clk_div < 2 || clk_div > 4095 || range < 2)
        return -1;
    la_dma_stop(d);
    for (size_t i = 0; i < d->n; i++)
        d->ring[i] = 0;
    d->last_pos = 0;

    pwm_start(d, clk_div, range);

    d->dma_page[DMA_ENABLE_REG] |= 1u << d->channel;
    dma_reset(d);
    d->dma_reg[DMA_CONBLK_AD] = d->mem_bus;
    d->dma_reg[DMA_CS] = DMA_CS_WAIT_WRITES | DMA_CS_PANIC_PRIORITY(15) | DMA_CS_PRIORITY(15)
                       | DMA_CS_ACTIVE;
    return 0;
}

size_t la_dma_position(la_dma *d)
{
    uint32_t cb = d->dma_reg[DMA_CONBLK_AD];
    uint32_t start = d->mem_bus;
    uint32_t end = start + (uint32_t)(2 * d->n * sizeof(dma_cb));
    if (cb >= start && cb < end)
        d->last_pos = ((cb - start) / sizeof(dma_cb)) / 2;
    return d->last_pos;
}

int la_dma_running(la_dma *d)
{
    return (d->dma_reg[DMA_CS] & DMA_CS_ACTIVE) != 0;
}

void la_dma_stop(la_dma *d)
{
    if (d->dma_reg)
        dma_reset(d);
    if (d->pwm && d->clk)
        pwm_stop(d);
}

volatile uint32_t *la_dma_ring(la_dma *d)
{
    return d->ring;
}

size_t la_dma_ring_len(la_dma *d)
{
    return d->n;
}

void la_dma_close(la_dma *d)
{
    if (!d)
        return;
    la_dma_stop(d);
    if (d->mem_virt)
        munmap(d->mem_virt, d->mem_size);
    if (d->mbox_fd >= 0 && d->mem_handle) {
        mbox_unlock(d->mbox_fd, d->mem_handle);
        mbox_release(d->mbox_fd, d->mem_handle);
    }
    if (d->dma_page)
        munmap((void *)d->dma_page, PAGE);
    if (d->pwm)
        munmap((void *)d->pwm, PAGE);
    if (d->clk)
        munmap((void *)d->clk, PAGE);
    if (d->mbox_fd >= 0)
        close(d->mbox_fd);
    if (d->mem_fd >= 0)
        close(d->mem_fd);
    free(d);
}
