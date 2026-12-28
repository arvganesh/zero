/*
 * InkLab synthetic EPD display sink — QEMU device model.
 *
 * Models an asynchronous frame-buffer submission pipeline with a
 * configurable synthetic delay. Boards with framebuffer-memory attached
 * also snapshot RAM and draw a grayscale console.
 *
 * All delays reported by this device are synthetic — TCG cannot
 * reproduce physical panel throughput or bus latency.
 *
 * Register map (32-bit LE, 4 KiB MMIO region):
 *   0x00  FRAMEBUF_ADDR_LO   WO   guest-physical address [31:0]
 *   0x04  FRAMEBUF_ADDR_HI   WO   guest-physical address [63:32]
 *   0x08  FRAMEBUF_SIZE      WO   bytes to consume from the buffer
 *   0x0C  CONTROL            RW   [0] submit (write-1-to-start)
 *                                 [1] irq-enable
 *   0x10  STATUS             RO   [0] busy
 *                                 [1] irq-pending (write-1-to-clear in CONTROL)
 *   0x14  WIDTH              RO   logical display width (pixels)
 *   0x18  HEIGHT             RO   logical display height (pixels)
 *   0x1C  SYNTHETIC_NS       RO   configured pipeline delay (nanoseconds)
 *   0x20  TICKS              RO   free-running µs counter
 *
 * SPDX-License-Identifier: MIT
 * Copyright (c) 2026 InkLab contributors
 */

#include "qemu/osdep.h"
#include "qemu/timer.h"
#include "ui/console.h"
#include "exec/address-spaces.h"
#include "hw/sysbus.h"
#include "hw/irq.h"
#include "hw/qdev-properties.h"
#include "migration/vmstate.h"
#include "qemu/log.h"
#include "qemu/module.h"
#include "qapi/error.h"

#define TYPE_INKLAB_EPD "inklab-epd"
OBJECT_DECLARE_SIMPLE_TYPE(InklabEpdState, INKLAB_EPD)

/* ── register offsets ──────────────────────────────────────────────── */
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
#define CTRL_IRQ_CLR    (1u << 2)   /* write-1-to-clear irq-pending */

/* STATUS bits */
#define STAT_BUSY       (1u << 0)
#define STAT_IRQ_PEND   (1u << 1)

struct InklabEpdState {
    SysBusDevice  parent_obj;

    MemoryRegion  mmio;
    qemu_irq      irq;

    /* device properties */
    uint32_t      width;
    uint32_t      height;
    uint64_t      synthetic_ns;      /* pipeline delay per submission   */

    /* guest-visible registers */
    uint64_t      fb_addr;
    uint32_t      fb_size;
    uint32_t      control;
    uint32_t      status;

    MemoryRegion *ram;
    uint64_t ram_base;
    QemuConsole *con;
    uint8_t *pixels;
    bool packed;
    bool dirty;

    /* internal */
    QEMUTimer    *timer;
    uint64_t      submit_start_ns;   /* QEMU time when submit began     */
};

/* Copy at submission so that the guest can reuse completed slots. */
static bool epd_snapshot(InklabEpdState *s)
{
    if (!s->ram) {
        return true;
    }
    uint64_t offset = s->fb_addr - s->ram_base;
    uint64_t size = memory_region_size(s->ram);
    size_t count = (size_t)s->width * s->height;
    if (offset >= size || s->fb_size > size - offset ||
        (s->fb_size != count && s->fb_size != count / 8)) {
        qemu_log_mask(LOG_GUEST_ERROR, "InkLab: invalid framebuffer\n");
        return false;
    }
    /* Reject holes and frames that straddle a reserved region. */
    MemoryRegionSection section = memory_region_find(get_system_memory(),
                                                      s->fb_addr, s->fb_size);
    bool valid = section.mr == s->ram && section.offset_within_region == offset &&
                 int128_eq(section.size, int128_make64(s->fb_size));
    if (section.mr) {
        memory_region_unref(section.mr);
    }
    if (!valid) {
        return false;
    }
    memcpy(s->pixels, (uint8_t *)memory_region_get_ram_ptr(s->ram) + offset,
           s->fb_size);
    s->packed = s->fb_size != count;
    return true;
}

static void epd_invalidate(void *opaque)
{
    InklabEpdState *s = opaque;
    s->dirty = true;
}

static void epd_update(void *opaque)
{
    InklabEpdState *s = opaque;
    if (!s->dirty || (s->status & STAT_BUSY)) {
        return;
    }
    DisplaySurface *surface = qemu_console_surface(s->con);
    for (unsigned y = 0; y < s->height; y++) {
        uint32_t *row = (uint32_t *)((uint8_t *)surface_data(surface) +
                                    y * surface_stride(surface));
        for (unsigned x = 0; x < s->width; x++) {
            unsigned i = y * s->width + x;
            uint8_t v = s->packed ?
                ((s->pixels[i / 8] & (128 >> (i % 8))) ? 255 : 0) :
                s->pixels[i];
            row[x] = v * 0x010101u;
        }
    }
    s->dirty = false;
    dpy_gfx_update(s->con, 0, 0, s->width, s->height);
}

static const GraphicHwOps epd_ops = {
    .invalidate = epd_invalidate,
    .gfx_update = epd_update,
};

/* ── timer callback ────────────────────────────────────────────────── */
static void inklab_epd_done(void *opaque)
{
    InklabEpdState *s = opaque;

    s->status &= ~STAT_BUSY;
    s->dirty = true;

    if (s->control & CTRL_IRQ_EN) {
        s->status |= STAT_IRQ_PEND;
        qemu_set_irq(s->irq, 1);
    }
}

/* ── MMIO read ─────────────────────────────────────────────────────── */
static uint64_t inklab_epd_read(void *opaque, hwaddr offset, unsigned size)
{
    InklabEpdState *s = opaque;
    uint32_t val = 0;

    switch (offset >> 2) {
    case REG_STATUS:
        val = s->status;
        break;
    case REG_CONTROL:
        val = s->control & (CTRL_IRQ_EN);
        break;
    case REG_WIDTH:
        val = s->width;
        break;
    case REG_HEIGHT:
        val = s->height;
        break;
    case REG_SYNTHETIC_NS:
        val = (uint32_t)s->synthetic_ns;   /* low 32 bits — sufficient  */
        break;
    case REG_TICKS:
        val = (uint32_t)(qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000);
        break;
    default:
        qemu_log_mask(LOG_GUEST_ERROR,
                      "%s: bad read offset 0x%" HWADDR_PRIx "\n",
                      __func__, offset);
        break;
    }

    return val;
}

/* ── MMIO write ────────────────────────────────────────────────────── */
static void inklab_epd_write(void *opaque, hwaddr offset, uint64_t val,
                             unsigned size)
{
    InklabEpdState *s = opaque;

    switch (offset >> 2) {
    case REG_FB_ADDR_LO:
        s->fb_addr = (s->fb_addr & ~0xffffffffULL) | (val & 0xffffffffULL);
        break;

    case REG_FB_ADDR_HI:
        s->fb_addr = (s->fb_addr & 0xffffffffULL)
                     | ((val & 0xffffffffULL) << 32);
        break;

    case REG_FB_SIZE:
        s->fb_size = val;
        break;

    case REG_CONTROL:
        s->control = val & CTRL_IRQ_EN;
        if (val & CTRL_SUBMIT) {
            /* start a new submission (must not already be busy) */
            if (!(s->status & STAT_BUSY) && s->fb_addr != 0 &&
                epd_snapshot(s)) {
                s->status |= STAT_BUSY;
                s->status &= ~STAT_IRQ_PEND;
                qemu_set_irq(s->irq, 0);
                s->submit_start_ns =
                    qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

                if (s->synthetic_ns > 0) {
                    timer_mod_ns(s->timer,
                                 s->submit_start_ns + s->synthetic_ns);
                } else {
                    /* zero delay — complete immediately */
                    inklab_epd_done(s);
                }
            }
        }

        if (val & CTRL_IRQ_CLR) {
            s->status &= ~STAT_IRQ_PEND;
            qemu_set_irq(s->irq, 0);
        }


        break;

    default:
        qemu_log_mask(LOG_GUEST_ERROR,
                      "%s: bad write offset 0x%" HWADDR_PRIx
                      " val 0x%" PRIx64 "\n",
                      __func__, offset, val);
        break;
    }
}

static const MemoryRegionOps inklab_epd_ops = {
    .read  = inklab_epd_read,
    .write = inklab_epd_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
    .valid = {
        .min_access_size = 4,
        .max_access_size = 4,
    },
};

/* ── device lifecycle ──────────────────────────────────────────────── */
static void inklab_epd_realize(DeviceState *dev, Error **errp)
{
    InklabEpdState *s = INKLAB_EPD(dev);

    if (s->ram) {
        if (!s->width || !s->height || s->width % 8 ||
            s->width > 4096 || s->height > 4096) {
            error_setg(errp, "Invalid InkLab panel dimensions");
            return;
        }
        s->pixels = g_malloc(s->width * s->height);
        memset(s->pixels, 255, s->width * s->height);
        s->con = graphic_console_init(dev, 0, &epd_ops, s);
        qemu_console_resize(s->con, s->width, s->height);
    }
    memory_region_init_io(&s->mmio, OBJECT(s), &inklab_epd_ops, s,
                          TYPE_INKLAB_EPD, 0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mmio);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq);

    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, inklab_epd_done, s);
    s->status = 0;
    s->control = 0;
    s->fb_addr = 0;
    s->fb_size = 0;
}

static void inklab_epd_reset(DeviceState *dev)
{
    InklabEpdState *s = INKLAB_EPD(dev);

    s->status   = 0;
    s->control  = 0;
    s->fb_addr  = 0;
    s->fb_size  = 0;
    timer_del(s->timer);
    qemu_set_irq(s->irq, 0);
    if (s->pixels) {
        memset(s->pixels, 255, s->width * s->height);
        s->dirty = true;
    }
}

/* ── migration ─────────────────────────────────────────────────────── */
static const VMStateDescription inklab_epd_vmstate = {
    .name = TYPE_INKLAB_EPD,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (VMStateField[]) {
        VMSTATE_UINT32_EQUAL(width,         InklabEpdState, NULL),
        VMSTATE_UINT32_EQUAL(height,        InklabEpdState, NULL),
        VMSTATE_UINT64(synthetic_ns,  InklabEpdState),
        VMSTATE_UINT64(fb_addr,       InklabEpdState),
        VMSTATE_UINT32(fb_size,       InklabEpdState),
        VMSTATE_UINT32(control,       InklabEpdState),
        VMSTATE_UINT32(status,        InklabEpdState),
        VMSTATE_TIMER_PTR(timer,      InklabEpdState),
        VMSTATE_END_OF_LIST()
    }
};

/* ── device properties ─────────────────────────────────────────────── */
static const Property inklab_epd_properties[] = {
    DEFINE_PROP_LINK("framebuffer-memory", InklabEpdState, ram,
                     TYPE_MEMORY_REGION, MemoryRegion *),
    DEFINE_PROP_UINT64("ram-base", InklabEpdState, ram_base, 0),
    DEFINE_PROP_UINT32("width",        InklabEpdState, width,        1264),
    DEFINE_PROP_UINT32("height",       InklabEpdState, height,       1680),
    DEFINE_PROP_UINT64("synthetic-ns", InklabEpdState, synthetic_ns, 0),
};

/* ── class init ────────────────────────────────────────────────────── */
static void inklab_epd_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = inklab_epd_realize;
    device_class_set_legacy_reset(dc, inklab_epd_reset);
    dc->vmsd    = &inklab_epd_vmstate;
    device_class_set_props(dc, inklab_epd_properties);
    set_bit(DEVICE_CATEGORY_DISPLAY, dc->categories);
    dc->desc = "InkLab synthetic EPD display sink";
}

static const TypeInfo inklab_epd_info = {
    .name          = TYPE_INKLAB_EPD,
    .parent        = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(InklabEpdState),
    .class_init    = inklab_epd_class_init,
};

static void inklab_epd_register_types(void)
{
    type_register_static(&inklab_epd_info);
}

type_init(inklab_epd_register_types)
