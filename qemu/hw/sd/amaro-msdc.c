/* SPDX-License-Identifier: GPL-2.0-or-later */
/* AO5 MSDC0, read-only PIO subset. The card is QEMU's standard eMMC. */
#include "qemu/osdep.h"
#include "hw/sysbus.h"
#include "hw/irq.h"
#include "hw/qdev-properties.h"
#include "hw/sd/sd.h"
#include "migration/vmstate.h"
#include "qemu/module.h"
#include "sdmmc-internal.h"

#define TYPE_AMARO_MSDC "amaro-msdc"
OBJECT_DECLARE_SIMPLE_TYPE(AmaroMsdc, AMARO_MSDC)

enum {
    CFG = 0x00, INT_STATUS = 0x0c, INT_EN = 0x10, FIFO = 0x14,
    RX = 0x1c, SDC_CFG = 0x30, CMD = 0x34, ARG = 0x38, STS = 0x3c,
    RESP0 = 0x40, RESP3 = 0x4c, BLK_NUM = 0x50,
    CMD_RDY = 1 << 8, CMD_TMO = 1 << 9, XFER_DONE = 1 << 12,
    DATA_TMO = 1 << 14, EVENTS = CMD_RDY | CMD_TMO | XFER_DONE | DATA_TMO,
    CFG_RST = 4, CLOCK_STABLE = 128, FIFO_SIZE = 128, SECTOR = 512,
    PW7_SECTORS = 30777344,
};

struct AmaroMsdc {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    qemu_irq irq;
    SDBus bus;
    uint32_t regs[0x54 / 4];
    uint8_t block[SECTOR];
    unsigned remaining;
    bool pw7_geometry;
};

#define REG(a) (s->regs[(a) / 4])

static void update(AmaroMsdc *s)
{
    qemu_set_irq(s->irq, !!(REG(INT_STATUS) & REG(INT_EN)));
}

static void reset_host(AmaroMsdc *s)
{
    memset(s->regs, 0, sizeof(s->regs));
    s->remaining = 0;
    REG(CFG) = CLOCK_STABLE;
    update(s);
}

static void msdc_reset(DeviceState *dev)
{
    reset_host(AMARO_MSDC(dev));
}

/* Restrict the commands reaching the card itself, including configuration
 * changes. A transfer has one fixed-size sector, no guest DMA addresses. */
static void command(AmaroMsdc *s, uint32_t raw)
{
    SDRequest req = { .cmd = raw & 63, .arg = REG(ARG) };
    uint8_t response[16] = {0};
    int kind;
    bool data = req.cmd == 8 || req.cmd == 17;

    switch (req.cmd) {
    case 0: kind = 0; break;
    case 1: kind = 3; break;
    case 2: case 9: kind = 2; break;
    case 3: case 8: case 13: case 17: kind = 1; break;
    case 7: kind = 7; break;
    default:
        REG(INT_STATUS) |= CMD_TMO;
        return;
    }
    if (!sdbus_get_inserted(&s->bus) || (REG(CFG) & 9) != 9 ||
        s->remaining || (raw & (1 << 13)) || ((raw >> 7) & 7) != kind ||
        ((raw >> 11) & 3) != data ||
        (data && (REG(BLK_NUM) != 1 || ((raw >> 16) & 4095) != SECTOR))) {
        REG(INT_STATUS) |= CMD_TMO;
        return;
    }

    /* The synthetic user area ends before the power-of-two backing file.
     * Enforce this even if a guest skips SEND_EXT_CSD. The card itself
     * continues to enforce its own, possibly smaller, media boundary. */
    if (s->pw7_geometry && req.cmd == 17 && req.arg >= PW7_SECTORS) {
        REG(RESP0) = ADDRESS_ERROR;
        REG(INT_STATUS) |= CMD_RDY | DATA_TMO;
        return;
    }

    int len = sdbus_do_command(&s->bus, &req, response);
    if (len != (kind == 0 ? 0 : kind == 2 ? 16 : 4)) {
        REG(INT_STATUS) |= CMD_TMO;
        return;
    }
    for (int i = 0; i < len; i += 4) {
        REG(RESP0 + len - 4 - i) = ldl_be_p(response + i);
    }
    REG(INT_STATUS) |= CMD_RDY;
    if (data) {
        if (!sdbus_data_ready(&s->bus)) {
            REG(INT_STATUS) |= DATA_TMO;
            return;
        }
        sdbus_read_data(&s->bus, s->block, SECTOR);
        if (s->pw7_geometry && req.cmd == 8 &&
            ldl_le_p(s->block + EXT_CSD_SEC_CNT) > PW7_SECTORS) {
            stl_le_p(s->block + EXT_CSD_SEC_CNT, PW7_SECTORS);
        }
        s->remaining = SECTOR;
    }
}

static uint64_t msdc_read(void *opaque, hwaddr addr, unsigned size)
{
    AmaroMsdc *s = opaque;
    switch (addr) {
    case RX: {
        if (s->remaining < 4) {
            return 0;
        }
        uint32_t word = ldl_le_p(s->block + SECTOR - s->remaining);
        s->remaining -= 4;
        if (!s->remaining) {
            REG(INT_STATUS) |= XFER_DONE;
            update(s);
        }
        return word;
    }
    case FIFO:
        return MIN(s->remaining, FIFO_SIZE);
    case STS:
        return s->remaining != 0;
    default:
        return addr < sizeof(s->regs) ? REG(addr) : 0;
    }
}

static void msdc_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    AmaroMsdc *s = opaque;
    switch (addr) {
    case CFG:
        if (val & CFG_RST) {
            reset_host(s);
        } else {
            REG(CFG) = val | CLOCK_STABLE;
        }
        break;
    case INT_STATUS:
        REG(INT_STATUS) &= ~val;
        break;
    case INT_EN:
        REG(INT_EN) = val & EVENTS;
        break;
    case FIFO:
        if (val & BIT(31)) {
            s->remaining = 0;
        }
        break;
    case ARG: case SDC_CFG: case BLK_NUM:
        REG(addr) = val;
        break;
    case CMD:
        REG(CMD) = val;
        command(s, val);
        break;
    }
    update(s);
}

static const MemoryRegionOps ops = {
    .read = msdc_read, .write = msdc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void msdc_init(Object *obj)
{
    AmaroMsdc *s = AMARO_MSDC(obj);
    SysBusDevice *bus = SYS_BUS_DEVICE(obj);
    qbus_init(&s->bus, sizeof(s->bus), TYPE_SD_BUS, DEVICE(obj), "sd-bus");
    memory_region_init_io(&s->mmio, obj, &ops, s, TYPE_AMARO_MSDC, 0x1000);
    sysbus_init_mmio(bus, &s->mmio);
    sysbus_init_irq(bus, &s->irq);
}

static const VMStateDescription msdc_vmstate = {
    .name = TYPE_AMARO_MSDC, .unmigratable = 1,
};

static const Property msdc_properties[] = {
    DEFINE_PROP_BOOL("pw7-geometry", AmaroMsdc, pw7_geometry, false),
};

static void msdc_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);
    dc->vmsd = &msdc_vmstate;
    device_class_set_props(dc, msdc_properties);
    device_class_set_legacy_reset(dc, msdc_reset);
    set_bit(DEVICE_CATEGORY_STORAGE, dc->categories);
    dc->desc = "AO5 MSDC eMMC host (read-only PIO)";
}

static const TypeInfo msdc_type = {
    .name = TYPE_AMARO_MSDC,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(AmaroMsdc),
    .instance_init = msdc_init,
    .class_init = msdc_class_init,
};

static void register_msdc(void)
{
    type_register_static(&msdc_type);
}

type_init(register_msdc)
