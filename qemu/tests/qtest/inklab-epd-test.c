/*
 * qtest suite for the InkLab EPD and AO5 HWTCON models.
 *
 * Verifies register read-back, submit lifecycle, status transitions,
 * interrupt delivery, and synthetic delay behaviour.
 *
 * Both virt and amaro use the private display page at 0x090c0000.
 *
 * SPDX-License-Identifier: MIT
 * Copyright (c) 2026 InkLab contributors
 */

#include "qemu/osdep.h"
#include "libqtest.h"
#include "qobject/qdict.h"

/* ── register offsets (mirror inklab-epd.c) ─────────────────────────── */
enum {
    REG_FB_ADDR_LO   = 0x00 >> 2,
    REG_FB_ADDR_HI   = 0x04 >> 2,
    REG_FB_SIZE      = 0x08 >> 2,
    REG_CONTROL      = 0x0C >> 2,
    REG_STATUS       = 0x10 >> 2,
    REG_WIDTH        = 0x14 >> 2,
    REG_HEIGHT       = 0x18 >> 2,
    REG_SYNTHETIC_NS = 0x1C >> 2,
    REG_TICKS        = 0x20 >> 2,
    REG_COUNT        = 0x24 >> 2,
};

/* CONTROL bits */
#define CTRL_SUBMIT     (1u << 0)
#define CTRL_IRQ_EN     (1u << 1)
#define CTRL_IRQ_CLR    (1u << 2)

/* STATUS bits */
#define STAT_BUSY       (1u << 0)
#define STAT_IRQ_PEND   (1u << 1)

/* MMIO base — must match what the machine model assigns */
#define EPD_BASE  0x090c0000ULL  /* VIRT_INKLAB_EPD in hw/arm/virt.c */

/* ── helpers ────────────────────────────────────────────────────────── */
static uint32_t epd_read(QTestState *qts, int reg)
{
    return qtest_readl(qts, EPD_BASE + reg * 4);
}

static void epd_write(QTestState *qts, int reg, uint32_t val)
{
    qtest_writel(qts, EPD_BASE + reg * 4, val);
}

static void epd_write64(QTestState *qts, int reg_lo, int reg_hi, uint64_t val)
{
    epd_write(qts, reg_lo, (uint32_t)(val & 0xffffffffULL));
    epd_write(qts, reg_hi, (uint32_t)(val >> 32));
}

/* ── test: initial state ───────────────────────────────────────────── */
static void test_initial_state(void)
{
    QTestState *qts = qtest_init("-M virt");
    uint32_t status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, ==, 0);
    g_assert_cmpuint(status & STAT_IRQ_PEND, ==, 0);
    uint32_t w = epd_read(qts, REG_WIDTH);
    uint32_t h = epd_read(qts, REG_HEIGHT);
    g_assert_cmpuint(w, ==, 1264);
    g_assert_cmpuint(h, ==, 1680);
    qtest_quit(qts);
}

/* ── test: register write / read-back ──────────────────────────────── */
static void test_register_rw(void)
{
    QTestState *qts = qtest_init("-M virt");
    epd_write(qts, REG_CONTROL, CTRL_IRQ_EN);
    uint32_t ctrl = epd_read(qts, REG_CONTROL);
    g_assert_cmpuint(ctrl & CTRL_IRQ_EN, !=, 0);
    epd_write(qts, REG_CONTROL, 0);
    ctrl = epd_read(qts, REG_CONTROL);
    g_assert_cmpuint(ctrl & CTRL_IRQ_EN, ==, 0);
    qtest_quit(qts);
}

/* ── test: submit lifecycle (zero delay) ───────────────────────────── */
static void test_submit_zero_delay(void)
{
    QTestState *qts = qtest_init("-M virt");
    epd_write64(qts, REG_FB_ADDR_LO, REG_FB_ADDR_HI, 0x50000000ULL);
    epd_write(qts, REG_FB_SIZE, 2 * 1024 * 1024);
    epd_write(qts, REG_CONTROL, CTRL_SUBMIT);
    uint32_t status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, ==, 0);
    qtest_quit(qts);
}

/* ── test: submit lifecycle (with delay) ───────────────────────────── */
static void test_submit_with_delay(void)
{
    QTestState *qts =
        qtest_init("-M virt -global inklab-epd.synthetic-ns=100000");
    epd_write64(qts, REG_FB_ADDR_LO, REG_FB_ADDR_HI, 0x50000000ULL);
    epd_write(qts, REG_FB_SIZE, 2 * 1024 * 1024);
    epd_write(qts, REG_CONTROL, CTRL_IRQ_EN);
    epd_write(qts, REG_CONTROL, CTRL_IRQ_EN | CTRL_SUBMIT);
    uint32_t status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, !=, 0);
    qtest_clock_step(qts, 1000 * 1000);  /* 1 ms */
    status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, ==, 0);
    g_assert_cmpuint(status & STAT_IRQ_PEND, !=, 0);
    epd_write(qts, REG_CONTROL, CTRL_IRQ_EN | CTRL_IRQ_CLR);
    status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_IRQ_PEND, ==, 0);
    qtest_quit(qts);
}

/* ── test: reject double-submit while busy ─────────────────────────── */
static void test_double_submit_rejected(void)
{
    QTestState *qts =
        qtest_init("-M virt -global inklab-epd.synthetic-ns=500000000");
    epd_write64(qts, REG_FB_ADDR_LO, REG_FB_ADDR_HI, 0x50000000ULL);
    epd_write(qts, REG_FB_SIZE, 2 * 1024 * 1024);
    epd_write(qts, REG_CONTROL, CTRL_SUBMIT);
    uint32_t status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, !=, 0);
    /* second submit while busy — should be ignored */
    epd_write(qts, REG_CONTROL, CTRL_SUBMIT);
    status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, !=, 0);
    qtest_quit(qts);
}

/* ── test: ticks counter advances ──────────────────────────────────── */
static void test_ticks_advance(void)
{
    QTestState *qts = qtest_init("-M virt");
    uint32_t t0 = epd_read(qts, REG_TICKS);
    qtest_clock_step(qts, 1000);  /* 1 µs */
    uint32_t t1 = epd_read(qts, REG_TICKS);
    g_assert_cmpuint(t1, >=, t0);
    qtest_quit(qts);
}

/* ── test: submit without fb_addr is ignored ───────────────────────── */
static void test_submit_no_addr(void)
{
    QTestState *qts = qtest_init("-M virt");
    epd_write(qts, REG_CONTROL, CTRL_SUBMIT);
    uint32_t status = epd_read(qts, REG_STATUS);
    g_assert_cmpuint(status & STAT_BUSY, ==, 0);
    qtest_quit(qts);
}

static void test_amaro(void)
{
    QTestState *qts = qtest_init("-M amaro");
    /* GICD_PIDR2, both GICR_TYPER affinity fields, 8250 LSR. */
    g_assert_cmpuint(qtest_readl(qts, 0x0c00ffe8) & 0xf0, ==, 0x30);
    g_assert_cmpuint(qtest_readl(qts, 0x0c08000c), ==, 0);
    g_assert_cmpuint(qtest_readl(qts, 0x0c0a000c), ==, 1);
    g_assert_cmpuint(qtest_readl(qts, 0x11002014) & 0x60, ==, 0x60);
    g_assert_cmpuint(epd_read(qts, REG_WIDTH), ==, 1272);
    g_assert_cmpuint(epd_read(qts, REG_HEIGHT), ==, 1696);
    epd_write(qts, REG_FB_SIZE, 1272 * 1696 / 8);
    static const uint32_t holes[][2] = {
        { 0x43000000, 0x43500000 },
        { 0x44600000, 0x45600000 },
        { 0x5f000000, 0x5f400000 },
    };
    for (unsigned i = 0; i < ARRAY_SIZE(holes); i++) {
        uint32_t start = holes[i][0], end = holes[i][1];
        qtest_writel(qts, start - 4, 123);
        qtest_writel(qts, start, 123);
        qtest_writel(qts, end - 4, 123);
        qtest_writel(qts, end, 123);
        g_assert_cmpuint(qtest_readl(qts, start - 4), ==, 123);
        g_assert_cmpuint(qtest_readl(qts, start), !=, 123);
        g_assert_cmpuint(qtest_readl(qts, end - 4), !=, 123);
        g_assert_cmpuint(qtest_readl(qts, end), ==, 123);
        epd_write(qts, REG_FB_ADDR_LO, start - 4);
        epd_write(qts, REG_CONTROL, CTRL_IRQ_EN | CTRL_SUBMIT);
        g_assert_cmpuint(epd_read(qts, REG_STATUS), ==, 0);
    }
    /* A frame crossing the end of RAM must never complete. */
    epd_write(qts, REG_FB_ADDR_LO, 0x7ffffff0);
    epd_write(qts, REG_CONTROL, CTRL_IRQ_EN | CTRL_SUBMIT);
    g_assert_cmpuint(epd_read(qts, REG_STATUS), ==, 0);
    epd_write(qts, REG_FB_ADDR_LO, 0x40800000);
    epd_write(qts, REG_CONTROL, CTRL_IRQ_EN | CTRL_SUBMIT);
    g_assert_cmpuint(epd_read(qts, REG_STATUS), ==, STAT_IRQ_PEND);
    epd_write(qts, REG_CONTROL, CTRL_IRQ_CLR);
    g_assert_cmpuint(epd_read(qts, REG_STATUS), ==, 0);
    qtest_quit(qts);
}

#define HWTCON_PIXELS (1272 * 1696)
#define HWTCON_IMAGE_BUS 0x88000000u
#define HWTCON_WORK_BUS 0x90000000u

static void check_hwtcon_pixels(QTestState *qts, bool full)
{
    static const char header[] = "P6\n1272 1696\n255\n";
    static const uint8_t levels[] = {255, 0, 170, 170, 51};
    g_autofree char *name = NULL;
    g_autofree char *ppm = NULL;
    gsize size;
    int fd = g_file_open_tmp("ao5-XXXXXX", &name, NULL);
    g_assert_cmpint(fd, >=, 0);
    close(fd);
    qtest_qmp_assert_success(qts, "{'execute':'screendump',"
                            "'arguments':{'filename':%s}}", name);
    g_assert_true(g_file_get_contents(name, &ppm, &size, NULL));
    unlink(name);
    g_assert_cmpuint(size, ==, sizeof(header) - 1 + 1272 * 1696 * 3);
    g_assert_cmpmem(ppm, sizeof(header) - 1, header, sizeof(header) - 1);
    /* White pixel preceding the ROI, then the four quantized samples. */
    const uint8_t *rgb = (uint8_t *)ppm + sizeof(header) - 1;
    for (unsigned i = 0; i < ARRAY_SIZE(levels); i++) {
        for (unsigned c = 0; c < 3; c++) {
            g_assert_cmpuint(rgb[(4 * 1272 + 7 + i) * 3 + c], ==, levels[i]);
        }
    }
    for (unsigned c = 0; c < 3; c++) {
        g_assert_cmpuint(rgb[c], ==, full ? 34 : 255);
        g_assert_cmpuint(rgb[(HWTCON_PIXELS - 1) * 3 + c], ==, full ? 221 : 255);
    }
}

static void reject_hwtcon_dma(QTestState *qts, uint32_t tag, uint32_t img,
                              uint32_t in, uint32_t out)
{
    const uint32_t base = 0x14000000;

    qtest_writel(qts, base + 0xdf00, out);
    qtest_writel(qts, base + 0xdf04, in);
    qtest_writel(qts, base + 0xdf08, img);
    qtest_writel(qts, base + 0xd028, tag | 1);
    qtest_writel(qts, base + 0xd028, tag);
    g_assert_cmpuint(qtest_readl(qts, base + 0xa004), ==, 0);
}

static void hwtcon_frame(bool translated, bool full)
{
    QTestState *qts = qtest_initf("-M amaro32 -global amaro-hwtcon.refresh-ns=100000 %s",
                                 translated ? "-global amaro-hwtcon.translated-dma=on" : "");
    const uint32_t base = 0x14000000;
    const uint32_t wb = translated ? HWTCON_WORK_BUS : 0x44d00000;
    const uint32_t ram = translated ? 0x41000000 : 0x40800000;
    const uint32_t img = translated ? HWTCON_IMAGE_BUS : ram;
    const uint32_t x = full ? 0 : 8, y = full ? 0 : 4;
    const uint32_t w = full ? 1272 : 16, h = full ? 1696 : 2;
    const uint32_t xy = (y << 16) | x, wh = (h << 16) | w;

    qtest_writel(qts, base + 0xd00c, (1696 << 16) | 1272);
    qtest_writel(qts, base + 0x8010, 0x103);
    qtest_writel(qts, base + 0x9010, 0x103);
    qtest_writel(qts, base + 0xa008, 1);
    qtest_writel(qts, base + 0xa014, 0x50);
    qtest_writel(qts, base + 0xa000, 3);
    qtest_writel(qts, base + 0xd020, xy);
    qtest_writel(qts, base + 0xd024, wh);
    if (translated) {
        /* Test-only windows reject physical addresses and shifted bases. */
        reject_hwtcon_dma(qts, 0x20, ram, wb, wb);
        reject_hwtcon_dma(qts, 0x20, img, 0x44d00000, 0x44d00000);
        reject_hwtcon_dma(qts, 0x20, img + 1, wb, wb);
        reject_hwtcon_dma(qts, 0x20, img - 1, wb, wb);
        reject_hwtcon_dma(qts, 0x20, UINT32_MAX, wb, wb);
        reject_hwtcon_dma(qts, 0x20, wb, wb, wb);
        reject_hwtcon_dma(qts, 0x20, img, wb + 1, wb);
        reject_hwtcon_dma(qts, 0x20, img, wb, wb + 1);
        reject_hwtcon_dma(qts, 0x20, img, wb + 2 * HWTCON_PIXELS,
                           wb + 2 * HWTCON_PIXELS);
        qtest_writel(qts, base + 0xd060, 64);
        qtest_writel(qts, base + 0xd064, 0x10000 | 1272);
        reject_hwtcon_dma(qts, 0x20, img, wb, wb);
        qtest_writel(qts, base + 0xd064, 1273);
        /* Only the final byte falls outside the image window. */
        qtest_writel(qts, base + 0xd020, 1693 << 16);
        qtest_writel(qts, base + 0xd024, (2 << 16) | 851);
        reject_hwtcon_dma(qts, 0x20, img, wb, wb);
        qtest_writel(qts, base + 0xd064, 65535);
        reject_hwtcon_dma(qts, 0x20, img, wb, wb);
        qtest_writel(qts, base + 0xd064, 1272);
        qtest_writel(qts, base + 0xd020, xy | 0x80000000u);
        reject_hwtcon_dma(qts, 0x20, img, wb, wb);
        qtest_writel(qts, base + 0xd020, xy);
    } else {
        /* The first row is in RAM, the second in a no-map hole. */
        reject_hwtcon_dma(qts, 0x20, 0x43000000 - 5 * 1272, wb, wb);
        reject_hwtcon_dma(qts, 0x20, HWTCON_IMAGE_BUS, wb, wb);
        reject_hwtcon_dma(qts, 0x20, img, HWTCON_WORK_BUS, HWTCON_WORK_BUS);
    }
    qtest_writel(qts, base + 0xd024, (2 << 16) | (full ? 1273 : 1272));
    reject_hwtcon_dma(qts, 0x20, img, wb, wb);
    qtest_writel(qts, base + 0xd024, wh);
    qtest_writeb(qts, ram, 0x21);
    qtest_writeb(qts, ram + HWTCON_PIXELS - 1, 0xdf);
    qtest_writeb(qts, ram + 4 * 1272 + 7, full ? 0xff : 0);
    qtest_writel(qts, ram + 4 * 1272 + 8, 0x36afa501);
    for (unsigned n = 0; n < 2; n++) {
        uint32_t addr = wb + n * 2 * HWTCON_PIXELS;
        uint32_t tag = (2 + n) << 4;
        if (translated && n) {
            reject_hwtcon_dma(qts, tag, img, wb, wb);
            reject_hwtcon_dma(qts, tag, img, wb + HWTCON_PIXELS,
                               wb + HWTCON_PIXELS);
            reject_hwtcon_dma(qts, tag, ram, addr, addr);
        }
        qtest_writel(qts, base + 0xdf08, img);
        qtest_writel(qts, base + 0xdf00, addr);
        qtest_writel(qts, base + 0xdf04, addr);
        qtest_writel(qts, base + 0xd028, tag | 1);
        qtest_writel(qts, base + 0xd028, tag);
        g_assert_cmpuint(qtest_readl(qts, base + 0xa004), ==, 1);
        g_assert_cmpuint(qtest_readl(qts, base + 0xd0e0), ==, xy);
        g_assert_cmpuint(qtest_readl(qts, base + 0xd0e4), ==, wh);
        qtest_writel(qts, base + 0xa004, 0);
        g_assert_cmpuint(qtest_readl(qts, base + 0xa004), ==, 0);
        if (!n) {
            qtest_writel(qts, base + 0x4204, 1);
            qtest_writel(qts, base + 0x6000, 7);
            qtest_clock_step(qts, 100000);
            g_assert_cmpuint(qtest_readl(qts, base + 0x4d58), ==, 0);
        }
    }
    qtest_writel(qts, base + 0x4004, 2);
    qtest_writel(qts, base + 0x400c, 1);
    qtest_writel(qts, base + 0x4d00, 3393);
    for (unsigned n = 0; n < 2; n++) {
        qtest_writel(qts, base + 0x4dc0, (x << 16) | (y + 1696 * n));
        qtest_writel(qts, base + 0x4dc4, (w << 16) | h);
        qtest_writel(qts, base + 0x4dc8, ((2 + n) << 4) | (10 + n));
    }
    qtest_writel(qts, base + 0x4d04, 12);
    qtest_writel(qts, base + 0x4204, 1);
    qtest_writel(qts, base + 0x7004, 0x0c000000);
    qtest_writel(qts, base + 0x7000, 0x800003ff);
    qtest_writel(qts, base + 0x6000, 7);
    /* DMA should have captured the samples by now. */
    qtest_writel(qts, ram + 4 * 1272 + 8, 0xffffffff);
    qtest_clock_step(qts, 99999);
    g_assert_cmpuint(qtest_readl(qts, base + 0x4d58), ==, 0);
    g_assert_cmpuint(qtest_readl(qts, base + 0x4008), ==, 0);
    qtest_clock_step(qts, 1);
    g_assert_cmpuint(qtest_readl(qts, base + 0x4d58), ==, 12);
    g_assert_cmpuint(qtest_readl(qts, base + 0x4008), ==, 2);
    check_hwtcon_pixels(qts, full);
    qtest_writel(qts, base + 0x4008, 0);
    qtest_writel(qts, base + 0x4d50, 12);
    qtest_writel(qts, base + 0x4d50, 0);
    g_assert_cmpuint(qtest_readl(qts, base + 0x4008), ==, 0);
    g_assert_cmpuint(qtest_readl(qts, base + 0x4d58), ==, 0);
    qtest_quit(qts);
}

static void test_amaro32_hwtcon(void)
{
    hwtcon_frame(false, false);
}

static void test_amaro32_hwtcon_translated(void)
{
    hwtcon_frame(true, false);
    hwtcon_frame(true, true);
}

#define DEADLINE_PATH "/machine/boot-deadline"

static void check_expirations(QTestState *qts, unsigned expected)
{
    QDict *reply = qtest_qmp(qts, "{'execute':'qom-get','arguments':"
                            "{'path':%s,'property':'expirations'}}",
                            DEADLINE_PATH);

    g_assert_cmpuint(qdict_get_int(reply, "return"), ==, expected);
    qobject_unref(reply);
}

static void check_deadline_reset(QTestState *qts, unsigned previous)
{
    QDict *event, *data;

    qtest_clock_step(qts, 99999);
    check_expirations(qts, previous);
    qtest_clock_step(qts, 1);
    check_expirations(qts, previous + 1);
    /* QEMU rate limits WATCHDOG events. RESET is sent on every reset. */
    if (!previous) {
        event = qtest_qmp_eventwait_ref(qts, "WATCHDOG");
        data = qdict_get_qdict(event, "data");
        g_assert_cmpstr(qdict_get_str(data, "action"), ==, "reset");
        qobject_unref(event);
    }
    event = qtest_qmp_eventwait_ref(qts, "RESET");
    data = qdict_get_qdict(event, "data");
    g_assert_true(qdict_get_bool(data, "guest"));
    g_assert_cmpstr(qdict_get_str(data, "reason"), ==, "guest-reset");
    qobject_unref(event);
    check_expirations(qts, previous + 1);
}

static void test_amaro32_deadline(void)
{
    QTestState *qts = qtest_init("-M amaro32 "
                                 "-global amaro-boot-deadline.timeout-ns=100000");

    /* Reset before expiry must replace the pending deadline. */
    qtest_clock_step(qts, 50000);
    qtest_system_reset(qts);
    check_deadline_reset(qts, 0);
    check_deadline_reset(qts, 1);
    qtest_quit(qts);
}

static void test_amaro32_deadline_once(void)
{
    QTestState *qts = qtest_init("-M amaro32 "
                                 "-global amaro-boot-deadline.timeout-ns=100000 "
                                 "-global amaro-boot-deadline.once=on");

    check_deadline_reset(qts, 0);
    qtest_clock_step(qts, 1000000);
    check_expirations(qts, 1);
    qtest_system_reset(qts);
    qtest_clock_step(qts, 1000000);
    check_expirations(qts, 1);
    qtest_quit(qts);
}

static void test_amaro32_deadline_disabled(void)
{
    QTestState *qts = qtest_init("-M amaro32");
    QDict *error = qtest_qmp_assert_failure_ref(qts,
        "{'execute':'qom-set','arguments':"
        "{'path':%s,'property':'expirations','value':1}}", DEADLINE_PATH);

    qobject_unref(error);
    qtest_clock_step(qts, 1000000000);
    check_expirations(qts, 0);
    qtest_system_reset(qts);
    qtest_clock_step(qts, 1000000000);
    check_expirations(qts, 0);
    qtest_quit(qts);
}

static void i2c_read_reg(QTestState *qts, uint8_t reg, uint32_t rx,
                         unsigned len, uint16_t status)
{
    const uint32_t bus = 0x1001e000, dma = 0x11000180, tx = 0x40201000;
    qtest_writeb(qts, tx, reg);
    qtest_writew(qts, bus + 0x10, 0x33e);
    qtest_writew(qts, bus + 0x08, 15);
    qtest_writew(qts, bus + 0x14, 1);
    qtest_writew(qts, bus + 0x18, 2);
    qtest_writew(qts, bus + 0x6c, len);
    qtest_writel(qts, dma + 0x1c, tx);
    qtest_writel(qts, dma + 0x20, rx);
    qtest_writel(qts, dma + 0x24, 1);
    qtest_writel(qts, dma + 0x28, len);
    qtest_writel(qts, dma + 8, 1);
    qtest_writew(qts, bus + 0x24, 1);
    g_assert_cmpuint(qtest_readw(qts, bus + 0x0c), ==, status);
    g_assert_cmpuint(qtest_readl(qts, dma + 8), ==, 0);
    qtest_writew(qts, bus + 0x0c, status);
    g_assert_cmpuint(qtest_readw(qts, bus + 0x0c), ==, 0);
}

static void test_amaro32_touch(void)
{
    QTestState *qts = qtest_init("-M amaro32");
    const uint32_t rx = 0x40202000, bus = 0x1001e000, eint = 0x1000b000;
    const unsigned pin = 1 << 15;
    qtest_writeb(qts, rx, 0xab);
    qtest_writew(qts, bus + 4, 0x48);
    i2c_read_reg(qts, 0xa3, rx, 1, 2); /* no Parade device */
    qtest_writew(qts, bus + 4, 0x70);
    i2c_read_reg(qts, 0x01, rx, 22, 2);
    i2c_read_reg(qts, 0x01, 0x42fffffc, 21, 2); /* crosses a RAM hole */
    i2c_read_reg(qts, 0x01, 0x1001e000, 21, 2); /* controller MMIO */
    g_assert_cmpuint(qtest_readb(qts, rx), ==, 0xab);
    i2c_read_reg(qts, 0xa3, rx, 1, 1);
    g_assert_cmpuint(qtest_readb(qts, rx), ==, 0x54);
    i2c_read_reg(qts, 0x9f, rx, 1, 1);
    g_assert_cmpuint(qtest_readb(qts, rx), ==, 0x52);
    g_assert_cmpuint(qtest_readl(qts, eint + 0x80), ==, pin);
    qtest_writel(qts, eint + 0x400, pin);
    qtest_writel(qts, eint + 0x100, pin);
    g_assert_cmpuint(qtest_readl(qts, eint + 0x80), ==, 0);
    qtest_qmp_assert_success(qts, "{'execute':'input-send-event',"
        "'arguments':{'events':["
        "{'type':'abs','data':{'axis':'x','value':32767}},"
        "{'type':'abs','data':{'axis':'y','value':32767}},"
        "{'type':'btn','data':{'button':'left','down':true}},"
        "{'type':'btn','data':{'button':'left','down':false}}]}}");
    /* Release is buffered until the guest reads the first report. */
    for (unsigned i = 0; i < 2; i++) {
        g_assert_cmpuint(qtest_readl(qts, eint), ==, pin);
        qtest_writel(qts, eint + 0x40, pin);
        g_assert_cmpuint(qtest_readl(qts, eint), ==, 0);
        i2c_read_reg(qts, 1, rx, 21, 1);
        g_assert_cmpuint(qtest_readb(qts, rx + 1), ==, 1 - i);
        g_assert_cmpuint(qtest_readb(qts, rx + 2), ==, (i << 6) | 4);
        g_assert_cmpuint(qtest_readb(qts, rx + 3), ==, 0xf8);
        g_assert_cmpuint(qtest_readb(qts, rx + 4), ==, 6);
        g_assert_cmpuint(qtest_readb(qts, rx + 5), ==, 0xa0);
        g_assert_cmpuint(qtest_readb(qts, rx + 10), ==, 0xff);
    }
    g_assert_cmpuint(qtest_readl(qts, eint), ==, 0);
    qtest_quit(qts);
}

static void touch_button(QTestState *qts, bool down)
{
    qtest_qmp_assert_success(qts, "{'execute':'input-send-event',"
        "'arguments':{'events':["
        "{'type':'btn','data':{'button':'left','down':%i}}]}}", down);
}

static void test_amaro32_touch_delay(void)
{
    QTestState *qts = qtest_init("-M amaro32 "
                                 "-global amaro-touch.input-delay-ms=8000");
    const uint32_t rx = 0x40202000, bus = 0x1001e000, eint = 0x1000b000;

    for (unsigned boot = 0; boot < 2; boot++) {
        if (boot) {
            qtest_system_reset(qts);
        }
        /* Input delivery is delayed independently of I2C probing. */
        qtest_writew(qts, bus + 4, 0x70);
        i2c_read_reg(qts, 0xa3, rx, 1, 1);
        g_assert_cmpuint(qtest_readb(qts, rx), ==, 0x54);
        qtest_clock_step(qts, 5000000000LL);
        touch_button(qts, true);
        touch_button(qts, false);
        g_assert_cmpuint(qtest_readl(qts, eint), ==, 0);
        qtest_clock_step(qts, 2999999999LL);
        qtest_qmp_assert_success(qts, "{'execute':'input-send-event',"
            "'arguments':{'events':["
            "{'type':'abs','data':{'axis':'x','value':32767}}]}}");
        touch_button(qts, true);
        g_assert_cmpuint(qtest_readl(qts, eint), ==, 0);
        qtest_clock_step(qts, 1);
        touch_button(qts, false); /* Held over the boundary, no ghost tap. */
        g_assert_cmpuint(qtest_readl(qts, eint), ==, 0);
        touch_button(qts, true);
        g_assert_cmpuint(qtest_readl(qts, eint), ==, 1 << 15);
        qtest_writel(qts, eint + 0x40, 1 << 15);
        i2c_read_reg(qts, 1, rx, 21, 1);
        g_assert_cmpuint(qtest_readb(qts, rx + 1), ==, 1);
        g_assert_cmpuint(qtest_readb(qts, rx + 2), ==, 4);
        g_assert_cmpuint(qtest_readb(qts, rx + 3), ==, 0xf8);
        /* Reset with an unread release to exercise queue teardown. */
        touch_button(qts, false);
        g_assert_cmpuint(qtest_readl(qts, eint), ==, 1 << 15);
    }
    qtest_quit(qts);
}

#define MSDC0 0x11230000u

static void msdc_cmd(QTestState *qts, uint32_t command, uint32_t arg,
                     uint32_t status)
{
    qtest_writel(qts, MSDC0 + 0x38, arg);
    qtest_writel(qts, MSDC0 + 0x34, command);
    g_assert_cmphex(qtest_readl(qts, MSDC0 + 12), ==, status);
    qtest_writel(qts, MSDC0 + 12, status);
    g_assert_cmphex(qtest_readl(qts, MSDC0 + 12), ==, 0);
}

static QTestState *msdc_start(const char *name, bool capped)
{
    const uint32_t ready = 0x100;
    QTestState *qts = qtest_initf("-M amaro32 %s -drive if=sd,format=raw,"
                                  "snapshot=on,file=%s",
                                  capped ? "-global amaro-msdc.pw7-geometry=on"
                                         : "", name);

    qtest_writel(qts, MSDC0, 4);
    qtest_writel(qts, MSDC0, 9);
    qtest_writel(qts, MSDC0 + 16, 0x5300);
    msdc_cmd(qts, 0, 0, ready);
    msdc_cmd(qts, 0x181, 0x40ff8000, ready);
    g_assert_cmphex(qtest_readl(qts, MSDC0 + 0x40) >> 30, ==, 3);
    msdc_cmd(qts, 0x102, 0, ready);
    msdc_cmd(qts, 0x83, 1 << 16, ready);
    msdc_cmd(qts, 0x109, 1 << 16, ready);
    msdc_cmd(qts, 0x387, 1 << 16, ready);
    qtest_writel(qts, MSDC0 + 0x50, 1);
    return qts;
}

static void test_amaro32_msdc(void)
{
    g_autofree char *name = NULL;
    const uint32_t sector = 0x02000880, ready = 0x100, reject = 0x200;
    const uint8_t marker[] = { 0x12, 0x34, 0x56, 0x78 };
    int fd = g_file_open_tmp("ao5-msdc-XXXXXX", &name, NULL);
    g_assert_cmpint(fd, >=, 0);
    g_assert_cmpint(ftruncate(fd, INT64_C(4) << 30), ==, 0);
    g_assert_cmpint(pwrite(fd, marker, 4, 7 * 512), ==, 4);
    close(fd);
    QTestState *qts = msdc_start(name, false);
    msdc_cmd(qts, sector | 0x2000 | 24, 7, reject); /* write */
    msdc_cmd(qts, 0x86, 0, reject); /* card configuration */
    msdc_cmd(qts, 0x01000891, 7, reject); /* malformed block size */
    msdc_cmd(qts, sector | 17, 7, ready);
    g_assert_cmpuint(qtest_readl(qts, MSDC0 + 0x14), ==, 128);
    msdc_cmd(qts, sector | 17, 8, reject); /* unread data */
    g_assert_cmphex(qtest_readl(qts, MSDC0 + 0x1c), ==, 0x78563412);
    for (int i = 1; i < 128; i++) {
        g_assert_cmpuint(qtest_readl(qts, MSDC0 + 12), ==, 0);
        g_assert_cmpuint(qtest_readl(qts, MSDC0 + 0x1c), ==, 0);
    }
    g_assert_cmpuint(qtest_readl(qts, MSDC0 + 0x14), ==, 0);
    g_assert_cmphex(qtest_readl(qts, MSDC0 + 12), ==, 0x1000);
    qtest_writel(qts, MSDC0 + 12, 0x1000);
    msdc_cmd(qts, sector | 17, 0x800000, ready | 0x4000); /* end of media */
    qtest_quit(qts);
    unlink(name);
}

static uint32_t msdc_block_word(QTestState *qts, unsigned byte_offset)
{
    uint32_t result = 0;

    for (unsigned offset = 0; offset < 512; offset += 4) {
        uint32_t word = qtest_readl(qts, MSDC0 + 0x1c);
        if (offset == byte_offset) {
            result = word;
        }
    }
    g_assert_cmphex(qtest_readl(qts, MSDC0 + 12), ==, 0x1000);
    qtest_writel(qts, MSDC0 + 12, 0x1000);
    return result;
}

static void msdc_geometry(unsigned gib, bool capped, uint32_t expected)
{
    g_autofree char *name = NULL;
    const uint8_t marker[] = { 0x12, 0x34, 0x56, 0x78 };
    const uint32_t sector = 0x02000880;
    int fd = g_file_open_tmp("ao5-geometry-XXXXXX", &name, NULL);
    QTestState *qts;

    g_assert_cmpint(fd, >=, 0);
    g_assert_cmpint(ftruncate(fd, (int64_t)gib << 30), ==, 0);
    g_assert_cmpint(pwrite(fd, marker, 4, (expected - 1) * INT64_C(512)), ==, 4);
    close(fd);
    qts = msdc_start(name, capped);
    if (capped && gib == 16) {
        /* No earlier capacity query is needed to hide the backing tail. */
        msdc_cmd(qts, sector | 17, expected, 0x4100);
        g_assert_cmpuint(qtest_readl(qts, MSDC0 + 0x14), ==, 0);
    }
    msdc_cmd(qts, sector | 8, 0, 0x100);
    g_assert_cmpuint(msdc_block_word(qts, 212), ==, expected);
    msdc_cmd(qts, sector | 0x2000 | 24, expected - 1, 0x200);
    msdc_cmd(qts, sector | 17, expected - 1, 0x100);
    g_assert_cmphex(msdc_block_word(qts, 0), ==, 0x78563412);
    msdc_cmd(qts, sector | 17, expected, 0x4100);
    g_assert_cmpuint(qtest_readl(qts, MSDC0 + 0x14), ==, 0);
    msdc_cmd(qts, sector | 17, UINT32_MAX, 0x4100);
    g_assert_cmpuint(qtest_readl(qts, MSDC0 + 0x14), ==, 0);
    qtest_quit(qts);
    unlink(name);
}

static void test_amaro32_msdc_geometry(void)
{
    msdc_geometry(16, false, 33554432);
    msdc_geometry(16, true, 30777344);
    msdc_geometry(4, true, 8388608);
}

/* ── main ───────────────────────────────────────────────────────────── */
int main(int argc, char **argv)
{
    g_test_init(&argc, &argv, NULL);

    qtest_add_func("/inklab-epd/initial-state",        test_initial_state);
    qtest_add_func("/inklab-epd/register-rw",          test_register_rw);
    qtest_add_func("/inklab-epd/submit-zero-delay",    test_submit_zero_delay);
    qtest_add_func("/inklab-epd/submit-no-addr",       test_submit_no_addr);
    qtest_add_func("/inklab-epd/double-submit",        test_double_submit_rejected);
    qtest_add_func("/inklab-epd/ticks-advance",        test_ticks_advance);
    qtest_add_func("/inklab-epd/submit-with-delay",    test_submit_with_delay);

    qtest_add_func("/inklab-epd/amaro", test_amaro);
    qtest_add_func("/inklab-epd/amaro32-hwtcon", test_amaro32_hwtcon);
    qtest_add_func("/inklab-epd/amaro32-hwtcon-translated",
                   test_amaro32_hwtcon_translated);
    qtest_add_func("/inklab-epd/amaro32-deadline", test_amaro32_deadline);
    qtest_add_func("/inklab-epd/amaro32-deadline-once",
                   test_amaro32_deadline_once);
    qtest_add_func("/inklab-epd/amaro32-deadline-disabled",
                   test_amaro32_deadline_disabled);
    qtest_add_func("/inklab-epd/amaro32-touch", test_amaro32_touch);
    qtest_add_func("/inklab-epd/amaro32-touch-delay", test_amaro32_touch_delay);
    qtest_add_func("/inklab-epd/amaro32-msdc", test_amaro32_msdc);
    qtest_add_func("/inklab-epd/amaro32-msdc-geometry",
                   test_amaro32_msdc_geometry);
    return g_test_run();
}
