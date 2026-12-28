/* SPDX-License-Identifier: GPL-2.0-or-later */
/* AO5 FocalTech default reports, MediaTek I2C2 combined DMA reads and EINT15. */
#include "qemu/osdep.h"
#include "qemu/module.h"
#include "qemu/timer.h"
#include "hw/sysbus.h"
#include "hw/irq.h"
#include "hw/qdev-properties.h"
#include "exec/address-spaces.h"
#include "migration/vmstate.h"
#include "qapi/error.h"
#include "ui/input.h"

#define TYPE_AMARO_TOUCH "amaro-touch"
OBJECT_DECLARE_SIMPLE_TYPE(AmaroTouch, AMARO_TOUCH)

enum {
    PIN = 1 << 15, REPORT_SIZE = 21, DEPTH = 32,
    SLAVE = 0x04, IRQ_MASK = 0x08, IRQ_STAT = 0x0c, CONTROL = 0x10,
    TX_COUNT = 0x14, TRANSACTIONS = 0x18, START = 0x24, RX_COUNT = 0x6c,
    DMA_EN = 0x08, DMA_CON = 0x18, TX = 0x1c, RX = 0x20,
    TX_LEN = 0x24, RX_LEN = 0x28, TX_HIGH = 0x54, RX_HIGH = 0x58,
    COMPLETE = 1, NACK = 2,
};

typedef struct {
    uint16_t x, y;
    uint8_t flag;
} Contact;

struct AmaroTouch {
    SysBusDevice parent_obj;
    MemoryRegion controller, dma, eint;
    MemoryRegion *ram;
    qemu_irq touch_irq, bus_irq;
    QemuInputHandlerState *input;
    /* Optional one-shot fault, counting I2C STARTs from the last reset. */
    char *fault;
    uint32_t fault_on;
    uint32_t input_delay_ms;
    struct {
        int64_t reset_ns;
        uint32_t transfers;
        uint16_t bus[0x100 / 4];
        uint32_t dma[0x80 / 4];
        uint32_t mask, domain, polarity, level, pending;
        Contact queue[DEPTH];
        unsigned head, used;
        uint16_t x, y;
        bool pressed, moved, button_pending, down;
    } state;
};

#define BUS(a) (s->state.bus[(a) / 4])
#define DMA(a) (s->state.dma[(a) / 4])

static void update(AmaroTouch *s)
{
    qemu_set_irq(s->bus_irq, !!(BUS(IRQ_MASK) & BUS(IRQ_STAT)));
    qemu_set_irq(s->touch_irq, !!(s->state.pending & s->state.domain &
                 ~s->state.mask & ~s->state.polarity & ~s->state.level & PIN));
}

/* Preserve press/release ordering even when the reader is refreshing.
 * Reserve space for release and merge consecutive motion samples. */
static bool enqueue(AmaroTouch *s, uint8_t flag)
{
    unsigned tail = (s->state.head + s->state.used) % DEPTH;
    unsigned last = (tail + DEPTH - 1) % DEPTH;
    Contact c = {s->state.x, s->state.y, flag};

    if (flag == 2 && s->state.used && s->state.queue[last].flag == 2) {
        s->state.queue[last] = c;
        return true;
    }
    if (s->state.used >= DEPTH - (flag != 1)) {
        return false;
    }
    s->state.queue[tail] = c;
    if (s->state.used++ == 0) {
        s->state.pending = PIN;
        update(s);
    }
    return true;
}

/* Cocoa sends a button change before its coordinates. Commit it at
 * input sync, or just before a second button change in the same batch. */
static void commit_button(AmaroTouch *s)
{
    if (s->state.button_pending) {
        if (s->state.down != s->state.pressed &&
            enqueue(s, s->state.down ? 0 : 1)) {
            s->state.pressed = s->state.down;
        }
        s->state.button_pending = false;
        s->state.moved = false;
    }
}

static void pointer_event(DeviceState *dev, QemuConsole *src, InputEvent *evt)
{
    AmaroTouch *s = AMARO_TOUCH(dev);

    if (evt->type == INPUT_EVENT_KIND_ABS) {
        InputMoveEvent *axis = evt->u.abs.data;
        int v = CLAMP(axis->value, 0, INPUT_EVENT_ABS_MAX);
        if (axis->axis == INPUT_AXIS_X) {
            s->state.x = qemu_input_scale_axis(v, 0, INPUT_EVENT_ABS_MAX, 0, 1272);
        } else if (axis->axis == INPUT_AXIS_Y) {
            s->state.y = qemu_input_scale_axis(v, 0, INPUT_EVENT_ABS_MAX, 0, 1696);
        }
        s->state.moved = true;
    } else if (evt->type == INPUT_EVENT_KIND_BTN) {
        InputBtnEvent *btn = evt->u.btn.data;
        if (btn->button == INPUT_BUTTON_LEFT) {
            /* Drop early edges, retaining absolute position. A later release
             * without a delivered press is ignored by commit_button(). */
            if (s->input_delay_ms &&
                qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - s->state.reset_ns <
                (int64_t)s->input_delay_ms * SCALE_MS) {
                return;
            }
            commit_button(s);
            s->state.down = btn->down;
            s->state.button_pending = true;
        }
    }
}

static void pointer_sync(DeviceState *dev)
{
    AmaroTouch *s = AMARO_TOUCH(dev);
    commit_button(s);
    if (s->state.pressed && s->state.moved) {
        enqueue(s, 2);
    }
    s->state.moved = false;
}

static const QemuInputHandler handler = {
    .name = "AO5 FocalTech touch",
    .mask = INPUT_EVENT_MASK_ABS | INPUT_EVENT_MASK_BTN,
    .event = pointer_event,
    .sync = pointer_sync,
};

/* Only access a single contiguous span of the board's RAM. Never
 * dispatch arbitrary guest DMA addresses to other MMIO devices. */
static bool ram_span(AmaroTouch *s, uint32_t addr, size_t size, hwaddr *offset)
{
    MemoryRegionSection sec = memory_region_find(get_system_memory(), addr, size);
    bool ok = sec.mr == s->ram && sec.offset_within_address_space == addr &&
              int128_eq(sec.size, int128_make64(size));
    if (ok) {
        *offset = sec.offset_within_region;
    }
    if (sec.mr) {
        memory_region_unref(sec.mr);
    }
    return ok;
}

static bool read_fts(AmaroTouch *s, const char *fault)
{
    uint8_t report[REPORT_SIZE], *ram;
    hwaddr tx, rx;
    unsigned len = BUS(RX_COUNT);

    if (BUS(SLAVE) != 0x70 || BUS(CONTROL) != 0x33e ||
        BUS(TX_COUNT) != 1 || BUS(TRANSACTIONS) != 2 ||
        DMA(DMA_EN) != 1 || DMA(DMA_CON) || DMA(TX_LEN) != 1 ||
        DMA(RX_LEN) != len || (len != 1 && len != REPORT_SIZE) ||
        DMA(TX_HIGH) || DMA(RX_HIGH) ||
        !ram_span(s, DMA(TX), 1, &tx) || !ram_span(s, DMA(RX), len, &rx)) {
        return false;
    }
    ram = memory_region_get_ram_ptr(s->ram);
    uint8_t reg = ram[tx];
    if (len == 1 && (reg == 0xa3 || reg == 0x9f)) {
        report[0] = reg == 0xa3 ? 0x54 : 0x52;
    } else if (reg == 1 && len == REPORT_SIZE) {
        memset(report, 0xff, sizeof(report));
        report[0] = report[1] = 0;
        if (s->state.used) {
            Contact c = s->state.queue[s->state.head];
            s->state.head = (s->state.head + 1) % DEPTH;
            s->state.used--;
            report[1] = c.flag == 1 ? 0 : 1;
            report[2] = (c.flag << 6) | (c.x >> 8);
            report[3] = c.x;
            report[4] = c.y >> 8; /* slot zero */
            report[5] = c.y;
            report[6] = c.flag == 1 ? 0 : 63;
            report[7] = 9;
            if (s->state.used) {
                s->state.pending = PIN;
            }
        }
    } else {
        return false;
    }
    if (fault && !strcmp(fault, "wrong-id") && len == 1) {
        report[0] ^= 1;
    } else if (fault && !strcmp(fault, "bad-report") && len == REPORT_SIZE) {
        /* An unsupported slot during release must cancel any pending tap. */
        report[4] |= 0x10;
    } else if (fault && !strcmp(fault, "short")) {
        /* Report completion despite the missing last DMA byte. */
        len--;
        if (!len) {
            return true;
        }
    }
    memcpy(ram + rx, report, len);
    memory_region_set_dirty(s->ram, rx, len);
    return true;
}

static uint64_t bus_read(void *opaque, hwaddr addr, unsigned size)
{
    AmaroTouch *s = opaque;
    return (addr & 3) ? 0 : BUS(addr);
}

static void bus_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    AmaroTouch *s = opaque;
    switch (addr) {
    case IRQ_STAT:
        BUS(IRQ_STAT) &= ~val;
        break;
    case START:
        if (val & 1) {
            const char *fault = NULL;
            if (s->fault_on && ++s->state.transfers == s->fault_on) {
                fault = s->fault;
            }
            if (fault && !strcmp(fault, "timeout")) {
                /* No IRQ or data, channel left active until driver teardown. */
                break;
            }
            if (fault && !strcmp(fault, "nack")) {
                BUS(IRQ_STAT) |= NACK;
            } else {
                BUS(IRQ_STAT) |= read_fts(s, fault) ? COMPLETE : NACK;
            }
            DMA(DMA_EN) = 0;
        }
        break;
    case SLAVE: case IRQ_MASK: case CONTROL:
    case TX_COUNT: case TRANSACTIONS: case RX_COUNT:
        BUS(addr) = val;
        break;
    }
    update(s);
}

static uint64_t dma_read(void *opaque, hwaddr addr, unsigned size)
{
    AmaroTouch *s = opaque;
    return DMA(addr);
}

static void dma_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    AmaroTouch *s = opaque;
    switch (addr) {
    case DMA_EN: case DMA_CON: case TX: case RX: case TX_LEN: case RX_LEN:
    case TX_HIGH: case RX_HIGH:
        DMA(addr) = val;
        break;
    }
}

static uint64_t eint_read(void *opaque, hwaddr addr, unsigned size)
{
    AmaroTouch *s = opaque;
    switch (addr) {
    case 0x000: return s->state.pending;
    case 0x080: return s->state.mask;
    case 0x140: return s->state.level;
    case 0x300: return s->state.polarity;
    case 0x400: return s->state.domain;
    default: return 0;
    }
}

static void eint_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    AmaroTouch *s = opaque;
    val &= PIN;
    switch (addr) {
    case 0x040: s->state.pending &= ~val; break;
    case 0x0c0: s->state.mask |= val; break;
    case 0x100: s->state.mask &= ~val; break;
    case 0x180: s->state.level |= val; break;
    case 0x1c0: s->state.level &= ~val; break;
    case 0x340: s->state.polarity |= val; break;
    case 0x380: s->state.polarity &= ~val; break;
    case 0x400: s->state.domain = val; break;
    }
    update(s);
}

static const MemoryRegionOps bus_ops = {
    .read = bus_read, .write = bus_write, .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 2, .max_access_size = 2 },
};

static const MemoryRegionOps dma_ops = {
    .read = dma_read, .write = dma_write, .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static const MemoryRegionOps eint_ops = {
    .read = eint_read, .write = eint_write, .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void touch_reset(DeviceState *dev)
{
    AmaroTouch *s = AMARO_TOUCH(dev);
    memset(&s->state, 0, sizeof(s->state));
    s->state.reset_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    s->state.mask = PIN;
    update(s);
}

static void touch_realize(DeviceState *dev, Error **errp)
{
    AmaroTouch *s = AMARO_TOUCH(dev);
    SysBusDevice *bus = SYS_BUS_DEVICE(dev);
    if (!!s->fault != !!s->fault_on ||
        (s->fault && strcmp(s->fault, "wrong-id") && strcmp(s->fault, "nack") &&
         strcmp(s->fault, "timeout") && strcmp(s->fault, "short") &&
         strcmp(s->fault, "bad-report"))) {
        error_setg(errp, "AO5 touch requires a valid fault and positive fault-on");
        return;
    }
    if (!s->ram) {
        error_setg(errp, "AO5 touch requires board RAM");
        return;
    }
    memory_region_init_io(&s->controller, OBJECT(dev), &bus_ops, s, "ao5.i2c2", 0x100);
    memory_region_init_io(&s->dma, OBJECT(dev), &dma_ops, s, "ao5.apdma2", 0x80);
    memory_region_init_io(&s->eint, OBJECT(dev), &eint_ops, s, "ao5.eint", 0x1000);
    sysbus_init_mmio(bus, &s->controller);
    sysbus_init_mmio(bus, &s->dma);
    sysbus_init_mmio(bus, &s->eint);
    sysbus_init_irq(bus, &s->touch_irq);
    sysbus_init_irq(bus, &s->bus_irq);
    s->input = qemu_input_handler_register(dev, &handler);
    qemu_input_handler_activate(s->input);
}

static void touch_unrealize(DeviceState *dev)
{
    qemu_input_handler_unregister(AMARO_TOUCH(dev)->input);
}

static const VMStateDescription touch_vmstate = {
    .name = TYPE_AMARO_TOUCH, .unmigratable = 1,
};

static const Property touch_properties[] = {
    DEFINE_PROP_STRING("fault", AmaroTouch, fault),
    DEFINE_PROP_UINT32("fault-on", AmaroTouch, fault_on, 0),
    DEFINE_PROP_UINT32("input-delay-ms", AmaroTouch, input_delay_ms, 0),
    DEFINE_PROP_LINK("ram", AmaroTouch, ram, TYPE_MEMORY_REGION, MemoryRegion *),
};

static void touch_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);
    dc->realize = touch_realize;
    dc->unrealize = touch_unrealize;
    dc->vmsd = &touch_vmstate;
    device_class_set_legacy_reset(dc, touch_reset);
    device_class_set_props(dc, touch_properties);
    set_bit(DEVICE_CATEGORY_INPUT, dc->categories);
    dc->desc = "AO5 FocalTech single-contact touch via I2C2 and EINT15";
}

static const TypeInfo touch_type = {
    .name = TYPE_AMARO_TOUCH,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(AmaroTouch),
    .class_init = touch_class_init,
};

static void register_touch(void)
{
    type_register_static(&touch_type);
}

type_init(register_touch)
