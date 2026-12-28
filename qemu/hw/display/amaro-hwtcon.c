/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * AO5 HWTCON v2 direct-register subset. See qemu/hwtcon.md.
 * Models ordered dual Y4 submissions and completion, not physical drive
 * waveforms. The panel and two logical work planes are private to QEMU.
 */
#include "qemu/osdep.h"
#include "qemu/atomic.h"
#include "qemu/bswap.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "qemu/module.h"
#include "hw/sysbus.h"
#include "hw/irq.h"
#include "hw/qdev-properties.h"
#include "ui/console.h"
#include "exec/address-spaces.h"
#include "qapi/error.h"
#include "migration/vmstate.h"

#define TYPE_AO5_HWTCON "amaro-hwtcon"
OBJECT_DECLARE_SIMPLE_TYPE(Ao5Hwtcon, AO5_HWTCON)

/* Fixed test windows only. No page tables or hardware IOMMU are modeled. */
#define IMAGE_BUS 0x88000000u
#define IMAGE_RAM 0x41000000u
#define WORK_BUS  0x90000000u

enum {
    WIDTH = 1272, HEIGHT = 1696, PIXELS = WIDTH * HEIGHT,
    WB0 = 0x44600000 + 7 * 1024 * 1024,
    WB1 = WB0 + PIXELS * 2,
    WF_INTEN = 0x4004, WF_INTSTA = 0x4008, WF_EN = 0x400c,
    SHADOW = 0x4204, DUAL = 0x4d00, ENABLE_LO = 0x4d04, ENABLE_HI = 0x4d08,
    END_CLR_LO = 0x4d50, END_CLR_HI = 0x4d54,
    END_LO = 0x4d58, END_HI = 0x4d5c,
    LUT_XY = 0x4dc0, LUT_WH = 0x4dc4, LUT_ID = 0x4dc8,
    DPI_EN = 0x6000, GR0 = 0x7000, GR1 = 0x7004,
    IMG_RDMA = 0x8010, WB_RDMA = 0x9010,
    WB_INTEN = 0xa000, WB_INTSTA = 0xa004, WB_EN = 0xa008,
    WB_RST = 0xa00c, WB_CFG = 0xa014,
    PANEL = 0xd00c, XY = 0xd020, WH = 0xd024, TRIGGER = 0xd028,
    BUF_CFG = 0xd060, PITCH = 0xd064, PIXEL_XY = 0xd0e0, PIXEL_WH = 0xd0e4,
    WB_OUT = 0xdf00, WB_IN = 0xdf04, IMG = 0xdf08, FLAGS = 0xdf0c,
};

typedef struct {
    uint32_t x, y, w, h, id, slot;
} Lut;

struct Ao5Hwtcon {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    MemoryRegion *ram;
    qemu_irq wb_irq, frame_irq, release_irq;
    QemuConsole *con;
    QEMUTimer *timer;
    uint64_t delay_ns;
    uint32_t frontlight_offset;
    uint32_t color[16];
    bool translated_dma;
    uint32_t regs[0x10000 / 4];
    Lut plane[2];
    unsigned passes, programmed;
    bool armed, running, dirty;
    uint8_t *image[2], *panel;
};

#define REG(off) (s->regs[(off) / 4])

static void update_irqs(Ao5Hwtcon *s)
{
    qemu_set_irq(s->wb_irq, !!(REG(WB_INTEN) & REG(WB_INTSTA)));
    qemu_set_irq(s->frame_irq, !!(REG(WF_INTEN) & REG(WF_INTSTA)));
    qemu_set_irq(s->release_irq, !!(REG(END_LO) | REG(END_HI)));
}

static void invalidate(void *opaque)
{
    Ao5Hwtcon *s = opaque;
    s->dirty = true;
}

/* The optional virtual lamp changes the observer's view only. Paper retains
 * the original Y4 reflectance. Black stays black and unlit paper is visible
 * in ambient light. These coefficients are illustrative, not calibrated. */
static void set_light(Ao5Hwtcon *s, uint32_t word)
{
    unsigned level = word & 255;
    unsigned warmth = (word >> 8) & 255;
    static const unsigned amber[3] = { 0, 31, 72 };

    if (!s->frontlight_offset) {
        level = 24;
        warmth = 0;
    } else if ((word >> 16) != 0x5a4c || level > 24 || warmth > 24) {
        level = warmth = 0;
    }
    memset(s->color, 0, sizeof(s->color));
    for (unsigned c = 0; c < ARRAY_SIZE(amber); c++) {
        unsigned white = 160 + (level * (95 * 24 - warmth * amber[c]) +
                                288) / 576;
        for (unsigned i = 0; i < ARRAY_SIZE(s->color); i++) {
            s->color[i] = (s->color[i] << 8) | ((i * white + 7) / 15);
        }
    }
}

static void draw(void *opaque)
{
    Ao5Hwtcon *s = opaque;
    if (!s->dirty) {
        return;
    }
    DisplaySurface *surface = qemu_console_surface(s->con);
    for (unsigned y = 0; y < HEIGHT; y++) {
        uint32_t *row = (uint32_t *)((uint8_t *)surface_data(surface) +
                                    y * surface_stride(surface));
        for (unsigned x = 0; x < WIDTH; x++) {
            row[x] = s->color[s->panel[y * WIDTH + x] >> 4];
        }
    }
    s->dirty = false;
    dpy_gfx_update(s->con, 0, 0, WIDTH, HEIGHT);
}

static const GraphicHwOps graphics = {
    .invalidate = invalidate,
    .gfx_update = draw,
};

/* Source reads may only touch one contiguous, CPU-visible AO5 RAM bank. */
static bool pipeline(Ao5Hwtcon *s)
{
    unsigned n = s->passes;
    unsigned x = REG(XY) & 0x3fff, y = (REG(XY) >> 16) & 0x3fff;
    unsigned w = REG(WH) & 0x3fff, h = (REG(WH) >> 16) & 0x3fff;
    unsigned pitch = REG(BUF_CFG) & 64 ? REG(PITCH) & 0xffff : WIDTH;
    unsigned id = (REG(TRIGGER) >> 4) & 63;
    uint32_t wb = n ? WB1 : WB0;
    Lut *first = &s->plane[0];

    if (s->translated_dma) {
        /* These are tokens for two private planes, never guest addresses. */
        wb = n ? WORK_BUS + 2 * PIXELS : WORK_BUS;
    }
    if (n >= 2 || REG(WB_INTSTA) || REG(END_LO) || REG(END_HI) ||
        REG(PANEL) != (HEIGHT << 16 | WIDTH) || (REG(FLAGS) & ~1u) ||
        !(REG(IMG_RDMA) & REG(WB_RDMA) & REG(WB_EN) & 1) ||
        REG(WB_CFG) != 0x50 || REG(WB_OUT) != wb || REG(WB_IN) != wb ||
        !w || !h || x + w > WIDTH || y + h > HEIGHT || pitch < x + w ||
        id < 2 || id > 61 || (id & 1) != n ||
        (n && (id != first->id + 1 || x != first->x || y != first->y ||
               w != first->w || h != first->h))) {
        return false;
    }
    hwaddr offset = (hwaddr)y * pitch + x;
    size_t span = (size_t)(h - 1) * pitch + w;
    hwaddr base = REG(IMG);

    if (s->translated_dma) {
        /* Check the entire strided rectangle before translating. Do not
         * allow a shifted base or masked-off bits to alias a valid window. */
        if (base != IMAGE_BUS || ((REG(XY) | REG(WH)) & 0xc000c000u) ||
            ((REG(BUF_CFG) & 64) && REG(PITCH) != pitch) ||
            offset >= PIXELS || span > PIXELS - offset) {
            return false;
        }
        base = IMAGE_RAM;
    }
    base += offset;
    MemoryRegionSection sec = memory_region_find(get_system_memory(), base, span);
    bool valid = sec.mr == s->ram && sec.offset_within_address_space == base &&
                 int128_eq(sec.size, int128_make64(span));
    if (valid) {
        uint8_t *src = (uint8_t *)memory_region_get_ram_ptr(s->ram) +
                       sec.offset_within_region;
        for (unsigned j = 0; j < h; j++) {
            memcpy(s->image[n] + (y + j) * WIDTH + x, src + j * pitch, w);
        }
    }
    if (sec.mr) {
        memory_region_unref(sec.mr);
    }
    if (!valid) {
        return false;
    }
    s->plane[n] = (Lut){x, y, w, h, id, 0};
    s->passes++;
    REG(PIXEL_XY) = REG(XY);
    REG(PIXEL_WH) = REG(WH);
    REG(WB_INTSTA) = 1;
    return true;
}

static bool program_lut(Ao5Hwtcon *s)
{
    unsigned n = s->programmed;
    if (s->passes != 2 || n >= 2 || REG(WB_INTSTA)) {
        return false;
    }
    Lut *p = &s->plane[n];
    if (REG(LUT_XY) != ((p->x << 16) | (p->y + n * HEIGHT)) ||
        REG(LUT_WH) != (p->w << 16 | p->h) || REG(LUT_ID) >> 4 != p->id ||
        (n && (REG(LUT_ID) & 15) != s->plane[0].slot + 1)) {
        return false;
    }
    p->slot = REG(LUT_ID) & 15;
    s->programmed++;
    return true;
}

static void finish(void *opaque)
{
    Ao5Hwtcon *s = opaque;
    Lut *p = &s->plane[0];
    /* Both passes must describe the same image. High nibble is model Y4. */
    for (unsigned j = p->y; j < p->y + p->h; j++) {
        unsigned i = j * WIDTH + p->x;
        for (unsigned k = i; k < i + p->w; k++) {
            s->panel[k] = (s->image[0][k] >> 4) * 17;
        }
    }
    if (s->frontlight_offset) {
        /* One aligned word at the fixed low or high reader location. Latch
         * it only here, so host repaints cannot alter a completed scan. */
        uint8_t *ram = memory_region_get_ram_ptr(s->ram);
        uint32_t *word = (uint32_t *)(ram + s->frontlight_offset);
        set_light(s, le32_to_cpu(qatomic_read(word)));
    }
    uint64_t mask = UINT64_C(3) << p->id;
    REG(END_LO) |= (uint32_t)mask;
    REG(END_HI) |= mask >> 32;
    REG(ENABLE_LO) &= ~REG(END_LO);
    REG(ENABLE_HI) &= ~REG(END_HI);
    REG(WF_INTSTA) |= 2;
    s->passes = s->programmed = 0;
    s->armed = s->running = false;
    s->dirty = true;
    update_irqs(s);
}

static bool start_scan(Ao5Hwtcon *s)
{
    if (!s->armed || s->running || !(REG(WF_EN) & 1) ||
        REG(DUAL) != (HEIGHT * 2 + 1) ||
        REG(GR0) != 0x800003ffu || REG(GR1) != 0x0c000000) {
        return false;
    }
    Lut *p = &s->plane[0];
    uint64_t mask = UINT64_C(3) << p->id;
    if ((REG(ENABLE_LO) | ((uint64_t)REG(ENABLE_HI) << 32)) != mask) {
        return false;
    }
    for (unsigned j = p->y; j < p->y + p->h; j++) {
        unsigned i = j * WIDTH + p->x;
        if (memcmp(s->image[0] + i, s->image[1] + i, p->w)) {
            return false;
        }
    }
    s->running = true;
    timer_mod_ns(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + s->delay_ns);
    return true;
}

static uint64_t read_reg(void *opaque, hwaddr addr, unsigned size)
{
    Ao5Hwtcon *s = opaque;
    return REG(addr);
}

static void write_reg(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Ao5Hwtcon *s = opaque;
    uint32_t old = REG(addr);
    bool ok = true;

    switch (addr) {
    case PIXEL_XY: case PIXEL_WH: case END_LO: case END_HI:
        return;
    case WB_INTSTA: case WF_INTSTA:
        REG(addr) &= val;
        break;
    case END_CLR_LO: case END_CLR_HI:
        REG(addr == END_CLR_LO ? END_LO : END_HI) &= ~val;
        break;
    case TRIGGER:
        REG(addr) = val;
        if ((val & 1) && !(old & 1)) {
            ok = pipeline(s);
        }
        break;
    case LUT_ID:
        REG(addr) = val;
        ok = program_lut(s);
        break;
    case SHADOW:
        if (val & 1) {
            s->armed = s->programmed == 2;
            ok = s->armed;
        }
        break;
    case DPI_EN:
        REG(addr) = val;
        if ((val & 7) == 7) {
            ok = start_scan(s);
        }
        break;
    case WB_RST:
        if (val & 1) {
            REG(WB_INTSTA) = REG(WB_EN) = 0;
        }
        break;
    case WF_INTEN: case WF_EN: case DUAL: case ENABLE_LO: case ENABLE_HI:
    case LUT_XY: case LUT_WH: case GR0: case GR1: case IMG_RDMA: case WB_RDMA:
    case WB_EN: case WB_CFG: case WB_INTEN: case PANEL: case XY: case WH:
    case BUF_CFG: case PITCH: case WB_IN: case WB_OUT: case IMG: case FLAGS:
        REG(addr) = val;
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "AO5 HWTCON unsupported +0x%" HWADDR_PRIx "\n", addr);
        return;
    }
    if (!ok) {
        qemu_log_mask(LOG_GUEST_ERROR, "AO5 rejected HWTCON +0x%" HWADDR_PRIx "\n", addr);
    }
    update_irqs(s);
}

static const MemoryRegionOps ops = {
    .read = read_reg,
    .write = write_reg,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void ao5_reset(DeviceState *dev)
{
    Ao5Hwtcon *s = AO5_HWTCON(dev);
    timer_del(s->timer);
    memset(s->regs, 0, sizeof(s->regs));
    memset(s->panel, 255, PIXELS);
    set_light(s, 0);
    s->passes = s->programmed = 0;
    s->armed = s->running = false;
    s->dirty = true;
    update_irqs(s);
}

static void ao5_realize(DeviceState *dev, Error **errp)
{
    Ao5Hwtcon *s = AO5_HWTCON(dev);
    SysBusDevice *bus = SYS_BUS_DEVICE(dev);
    if (!s->ram || s->delay_ns > 1000000000) {
        error_setg(errp, "AO5 requires RAM and a refresh delay of at most 1 s");
        return;
    }
    if (s->frontlight_offset &&
        ((s->frontlight_offset != 0x400100 &&
          s->frontlight_offset != 0x6400100) ||
         !memory_region_is_ram(s->ram) ||
         memory_region_size(s->ram) < s->frontlight_offset + 4)) {
        error_setg(errp, "Invalid AO5 frontlight-offset for reader RAM");
        return;
    }
    memory_region_init_io(&s->mmio, OBJECT(dev), &ops, s, TYPE_AO5_HWTCON, 0x10000);
    sysbus_init_mmio(bus, &s->mmio);
    sysbus_init_irq(bus, &s->wb_irq);
    sysbus_init_irq(bus, &s->frame_irq);
    sysbus_init_irq(bus, &s->release_irq);
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, finish, s);
    s->panel = g_malloc(PIXELS);
    s->image[0] = g_malloc(PIXELS);
    s->image[1] = g_malloc(PIXELS);
    s->con = graphic_console_init(dev, 0, &graphics, s);
    qemu_console_resize(s->con, WIDTH, HEIGHT);
}

static void ao5_unrealize(DeviceState *dev)
{
    Ao5Hwtcon *s = AO5_HWTCON(dev);
    timer_free(s->timer);
    graphic_console_close(s->con);
    g_free(s->panel);
    g_free(s->image[0]);
    g_free(s->image[1]);
}

static const Property properties[] = {
    DEFINE_PROP_LINK("ram", Ao5Hwtcon, ram, TYPE_MEMORY_REGION, MemoryRegion *),
    DEFINE_PROP_UINT64("refresh-ns", Ao5Hwtcon, delay_ns, 100000),
    DEFINE_PROP_UINT32("frontlight-offset", Ao5Hwtcon, frontlight_offset, 0),
    DEFINE_PROP_BOOL("translated-dma", Ao5Hwtcon, translated_dma, false),
};

static const VMStateDescription vmstate = {
    .name = TYPE_AO5_HWTCON,
    .unmigratable = 1,
};

static void class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);
    dc->realize = ao5_realize;
    dc->unrealize = ao5_unrealize;
    dc->vmsd = &vmstate;
    device_class_set_legacy_reset(dc, ao5_reset);
    device_class_set_props(dc, properties);
    set_bit(DEVICE_CATEGORY_DISPLAY, dc->categories);
    dc->desc = "AO5 dual-mode HWTCON v2 register subset";
}

static const TypeInfo ao5_type = {
    .name = TYPE_AO5_HWTCON,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Ao5Hwtcon),
    .class_init = class_init,
};

static void register_ao5(void)
{
    type_register_static(&ao5_type);
}

type_init(register_ao5)
