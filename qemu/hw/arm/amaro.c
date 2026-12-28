/* SPDX-License-Identifier: GPL-2.0-or-later */
/* AO5 bring-up machine. Map from the 5.20.3 FIT fdt-mt8113-ao5. */
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "qemu/error-report.h"
#include "qemu/datadir.h"
#include "qemu/timer.h"
#include "qemu/option.h"
#include "hw/loader.h"
#include "qemu/units.h"
#include "system/system.h"
#include "system/watchdog.h"
#include "system/block-backend.h"
#include "system/blockdev.h"
#include "hw/sd/sd.h"
#include "exec/address-spaces.h"
#include "hw/boards.h"
#include "hw/arm/boot.h"
#include "hw/char/serial-mm.h"
#include "hw/display/inklab-epd.h"
#include "hw/intc/arm_gicv3_common.h"
#include "hw/qdev-properties.h"
#include "hw/qdev-properties-system.h"
#include "qobject/qlist.h"
#include "target/arm/cpu.h"
#include "target/arm/gtimer.h"

#define AO5_RAM 0x40000000
#define AO5_SPIS 256

/*
 * Simulation-only deadline for a single boot attempt. There is no guest
 * register or interrupt. Virtual time continues while the CPUs wait for
 * interrupts, and reset starts another full interval unless once is set.
 */
#define TYPE_AMARO_BOOT_DEADLINE "amaro-boot-deadline"
OBJECT_DECLARE_SIMPLE_TYPE(AmaroBootDeadline, AMARO_BOOT_DEADLINE)

struct AmaroBootDeadline {
    SysBusDevice parent_obj;
    QEMUTimer timer;
    uint64_t timeout_ns;
    uint64_t expirations;
    bool once;
};

OBJECT_DEFINE_SIMPLE_TYPE(AmaroBootDeadline, boot_deadline,
                          AMARO_BOOT_DEADLINE, SYS_BUS_DEVICE)

static void boot_deadline_expired(void *opaque)
{
    AmaroBootDeadline *s = opaque;

    s->expirations++;
    watchdog_perform_action();
}

static void boot_deadline_reset(DeviceState *dev)
{
    AmaroBootDeadline *s = AMARO_BOOT_DEADLINE(dev);
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    timer_del(&s->timer);
    if (s->timeout_ns && !(s->once && s->expirations)) {
        /* QEMU timer expiry uses signed absolute nanoseconds. */
        timer_mod_ns(&s->timer, now + MIN(s->timeout_ns,
                                         (uint64_t)(INT64_MAX - now)));
    }
}

static void boot_deadline_init(Object *obj)
{
    AmaroBootDeadline *s = AMARO_BOOT_DEADLINE(obj);

    timer_init_ns(&s->timer, QEMU_CLOCK_VIRTUAL, boot_deadline_expired, s);
    object_property_add_uint64_ptr(obj, "expirations", &s->expirations,
                                   OBJ_PROP_FLAG_READ);
}

static void boot_deadline_finalize(Object *obj)
{
    AmaroBootDeadline *s = AMARO_BOOT_DEADLINE(obj);

    timer_del(&s->timer);
    timer_deinit(&s->timer);
}

static const Property boot_deadline_properties[] = {
    DEFINE_PROP_UINT64("timeout-ns", AmaroBootDeadline, timeout_ns, 0),
    DEFINE_PROP_BOOL("once", AmaroBootDeadline, once, false),
};

static void boot_deadline_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->user_creatable = false;
    device_class_set_legacy_reset(dc, boot_deadline_reset);
    device_class_set_props(dc, boot_deadline_properties);
}

/*
 * Simulation-only journal. No guest-controlled DMA addresses or block
 * geometry. Index zero refers to the sector AFTER the immutable header.
 * The window is inert when the machine has no journal drive.
 *
 * Guest selects one 512-byte block at +4. Read command 1 at +8
 * populates the buffer at +0x200. Write command 2 requires all 128
 * words populated since selection. Status at +12 is idle (0), success
 * (1) or failure (2). The 32-byte shelf identity at +0x20 is read-only.
 * Both fault settings count write attempts since machine reset.
 */
#define TYPE_AMARO_JOURNAL "amaro-journal"
#define JOURNAL_BLOCK 512
#define JOURNAL_COUNT 64
#define JOURNAL_BYTES ((JOURNAL_COUNT + 1) * JOURNAL_BLOCK)
#define JOURNAL_DATA 0x200
OBJECT_DECLARE_SIMPLE_TYPE(AmaroJournal, AMARO_JOURNAL)

struct AmaroJournal {
    SysBusDevice parent_obj;
    MemoryRegion mmio;
    BlockBackend *blk;
    uint8_t shelf[32];
    uint8_t data[JOURNAL_BLOCK];
    uint32_t dirty[4];
    uint32_t index;
    uint32_t status;
    bool selected;
    uint64_t reads, writes, flushes;
    uint64_t cut_write, fail_write;
};

OBJECT_DEFINE_SIMPLE_TYPE(AmaroJournal, amaro_journal,
                          AMARO_JOURNAL, SYS_BUS_DEVICE)

static void journal_clear(AmaroJournal *s)
{
    s->selected = false;
    memset(s->dirty, 0, sizeof(s->dirty));
    memset(s->data, 0, sizeof(s->data));
}

static void journal_reset(DeviceState *dev)
{
    AmaroJournal *s = AMARO_JOURNAL(dev);

    journal_clear(s);
    s->index = 0;
    s->status = 0;
    s->reads = s->writes = s->flushes = 0;
}

static uint64_t journal_read(void *opaque, hwaddr addr, unsigned size)
{
    AmaroJournal *s = opaque;

    if (!s->blk) {
        return 0;
    }
    switch (addr) {
    case 0:
        return 0x314d564e; /* NVM1 */
    case 4:
        return s->index;
    case 12:
        return s->status;
    case 0x20 ... 0x3c:
        return ldl_le_p(s->shelf + (addr - 0x20));
    case JOURNAL_DATA ... JOURNAL_DATA + JOURNAL_BLOCK - 4:
        return ldl_le_p(s->data + (addr - JOURNAL_DATA));
    default:
        return 0;
    }
}

static bool journal_command(AmaroJournal *s, uint32_t command)
{
    int64_t offset;
    bool cut;

    if (!s->selected || s->index >= JOURNAL_COUNT) {
        return false;
    }
    offset = (s->index + 1) * JOURNAL_BLOCK;
    if (command == 1) {
        s->reads++;
        return blk_pread(s->blk, offset, JOURNAL_BLOCK, s->data, 0) == 0;
    }
    if (command != 2) {
        return false;
    }
    for (unsigned i = 0; i < ARRAY_SIZE(s->dirty); i++) {
        if (s->dirty[i] != UINT32_MAX) {
            return false;
        }
    }
    s->writes++;
    if (s->writes == s->fail_write) {
        return false;
    }
    cut = s->writes == s->cut_write;
    if (blk_pwrite(s->blk, offset, cut ? 64 : JOURNAL_BLOCK, s->data, 0) < 0 ||
        blk_flush(s->blk) < 0) {
        return false;
    }
    s->flushes++;
    return !cut;
}

static void journal_write(void *opaque, hwaddr addr, uint64_t value,
                          unsigned size)
{
    AmaroJournal *s = opaque;

    if (!s->blk) {
        return;
    }
    if (addr == 4) {
        journal_clear(s);
        s->index = value;
        s->selected = s->index < JOURNAL_COUNT;
        s->status = s->selected ? 0 : 2;
        return;
    }
    if (s->selected && addr >= JOURNAL_DATA &&
        addr < JOURNAL_DATA + JOURNAL_BLOCK) {
        unsigned word = (addr - JOURNAL_DATA) / 4;

        stl_le_p(s->data + word * 4, value);
        s->dirty[word / 32] |= 1u << (word % 32);
        return;
    }
    /* Consume the selection even on failure. A failed read must never
     * return stale bytes and no command can replay a previous write. */
    if (addr == 8 && journal_command(s, value)) {
        memset(s->dirty, 0, sizeof(s->dirty));
        s->selected = false;
        s->status = 1;
    } else {
        journal_clear(s);
        s->status = 2;
    }
}

static const MemoryRegionOps journal_ops = {
    .read = journal_read,
    .write = journal_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

/* The block layer rounds lengths up to sectors. Also check the exact
 * byte count on the local file, including when passed via -add-fd. */
static bool journal_file_ok(DriveInfo *drive)
{
    const char *file = qemu_opt_get(drive->opts, "file");
    struct stat st;
    int rc;

    if (!file || g_strcmp0(qemu_opt_get(drive->opts, "format"), "raw")) {
        return false;
    }
    if (g_str_has_prefix(file, "/dev/fdset/")) {
        int fd = qemu_open(file, O_RDWR, NULL);

        if (fd < 0) {
            return false;
        }
        rc = fstat(fd, &st);
        qemu_close(fd);
    } else {
        rc = stat(file, &st);
    }
    return rc == 0 && S_ISREG(st.st_mode) && st.st_size == JOURNAL_BYTES;
}

static void journal_realize(DeviceState *dev, Error **errp)
{
    AmaroJournal *s = AMARO_JOURNAL(dev);
    uint8_t header[JOURNAL_BLOCK];
    static const uint8_t zero[JOURNAL_BLOCK];
    DriveInfo *drive;

    if (!s->blk) {
        return;
    }
    drive = blk_legacy_dinfo(s->blk);
    if (!drive || drive != drive_get(IF_PFLASH, 0, 0) ||
        !journal_file_ok(drive) || !blk_supports_write_perm(s->blk) ||
        (blk_get_flags(s->blk) & BDRV_O_NO_FLUSH) ||
        !blk_bs(s->blk) ||
        g_strcmp0(bdrv_get_format_name(blk_bs(s->blk)), "raw") ||
        blk_getlength(s->blk) != JOURNAL_BYTES) {
        error_setg(errp, "amaro-journal requires a flushable writable raw "
                   "file of exactly %d bytes", JOURNAL_BYTES);
        return;
    }
    if (blk_set_perm(s->blk, BLK_PERM_CONSISTENT_READ | BLK_PERM_WRITE,
                     BLK_PERM_CONSISTENT_READ, errp) < 0) {
        return;
    }
    if (blk_pread(s->blk, 0, sizeof(header), header, 0) < 0 ||
        memcmp(header, "ZERONVM1", 8) ||
        !memcmp(header + 8, zero, sizeof(s->shelf)) ||
        memcmp(header + 40, zero, JOURNAL_BLOCK - 40)) {
        error_setg(errp, "invalid amaro-journal header");
        return;
    }
    memcpy(s->shelf, header + 8, sizeof(s->shelf));
}

static void amaro_journal_init(Object *obj)
{
    AmaroJournal *s = AMARO_JOURNAL(obj);

    memory_region_init_io(&s->mmio, obj, &journal_ops, s, TYPE_AMARO_JOURNAL,
                          4096);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mmio);
    object_property_add_uint64_ptr(obj, "reads", &s->reads, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "writes", &s->writes,
                                   OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "flushes", &s->flushes,
                                   OBJ_PROP_FLAG_READ);
}

static void amaro_journal_finalize(Object *obj)
{
}

static const Property journal_properties[] = {
    DEFINE_PROP_DRIVE("drive", AmaroJournal, blk),
    DEFINE_PROP_UINT64("cut-write", AmaroJournal, cut_write, 0),
    DEFINE_PROP_UINT64("fail-write", AmaroJournal, fail_write, 0),
};

static void amaro_journal_class_init(ObjectClass *klass, void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->user_creatable = false;
    dc->realize = journal_realize;
    device_class_set_legacy_reset(dc, journal_reset);
    device_class_set_props(dc, journal_properties);
}

static void amaro_setup(MachineState *ms, bool el2)
{
    static struct arm_boot_info boot;
    MemoryRegion *mem = get_system_memory();
    DeviceState *gic = qdev_new("arm-gicv3");
    SysBusDevice *bus = SYS_BUS_DEVICE(gic);
    QList *redists = qlist_new();
    unsigned n = ms->smp.cpus;

    /* Owner's live /proc/iomem and FDT no-map intervals. Model the
     * Linux-visible banks, leaving holes for firmware and devices. */
    static const struct { hwaddr start, end; } banks[] = {
        { 0x40000000, 0x43000000 },
        { 0x43500000, 0x44600000 },
        { 0x45600000, 0x5f000000 },
        { 0x5f400000, 0x80000000 },
    };
    if (ms->ram_size != GiB) {
        error_report("amaro requires 1 GiB RAM");
        exit(1);
    }
    for (unsigned i = 0; i < ARRAY_SIZE(banks); i++) {
        MemoryRegion *bank = g_new0(MemoryRegion, 1);
        g_autofree char *name = g_strdup_printf("ao5.bank%u", i);
        memory_region_init_alias(bank, OBJECT(ms), name, ms->ram,
                                 banks[i].start - AO5_RAM,
                                 banks[i].end - banks[i].start);
        memory_region_add_subregion(mem, banks[i].start, bank);
    }
    for (unsigned i = 0; i < n; i++) {
        Object *cpu = object_new(ms->cpu_type);
        object_property_set_bool(cpu, "has_el3", false, &error_fatal);
        object_property_set_bool(cpu, "has_el2", el2, &error_fatal);
        object_property_set_int(cpu, "cntfrq", 13000000, &error_fatal);
        object_property_set_int(cpu, "mp-affinity", i, &error_fatal);
        qdev_realize_and_unref(DEVICE(cpu), NULL, &error_fatal);
    }
    qdev_prop_set_uint32(gic, "revision", 3);
    qdev_prop_set_uint32(gic, "num-cpu", n);
    qdev_prop_set_uint32(gic, "num-irq", AO5_SPIS + 32);
    qlist_append_int(redists, n);
    qdev_prop_set_array(gic, "redist-region-count", redists);
    sysbus_realize_and_unref(bus, &error_fatal);
    sysbus_mmio_map(bus, 0, 0x0c000000);
    sysbus_mmio_map(bus, 1, 0x0c080000);
    for (unsigned i = 0; i < n; i++) {
        DeviceState *cpu = DEVICE(qemu_get_cpu(i));
        unsigned base = AO5_SPIS + i * 32;
        qdev_connect_gpio_out(cpu, GTIMER_PHYS, qdev_get_gpio_in(gic, base + 30));
        qdev_connect_gpio_out(cpu, GTIMER_VIRT, qdev_get_gpio_in(gic, base + 27));
        sysbus_connect_irq(bus, i, qdev_get_gpio_in(cpu, ARM_CPU_IRQ));
        sysbus_connect_irq(bus, i + n, qdev_get_gpio_in(cpu, ARM_CPU_FIQ));
    }
    serial_mm_init(mem, 0x11002000, 2, qdev_get_gpio_in(gic, 24),
                   26000000 / 16, serial_hd(0), DEVICE_LITTLE_ENDIAN);
    if (el2) {
        DriveInfo *disk = drive_get(IF_SD, 0, 0);
        DriveInfo *store = drive_get(IF_PFLASH, 0, 0);
        DeviceState *journal = qdev_new(TYPE_AMARO_JOURNAL);

        object_property_add_child(OBJECT(ms), "journal", OBJECT(journal));
        if (store) {
            qdev_prop_set_drive_err(journal, "drive",
                                    blk_by_legacy_dinfo(store), &error_fatal);
        }
        sysbus_realize_and_unref(SYS_BUS_DEVICE(journal), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(journal), 0, 0x110ff000);

        DeviceState *msdc = sysbus_create_simple("amaro-msdc", 0x11230000,
                                               qdev_get_gpio_in(gic, 20));
        if (disk) {
            DeviceState *card = qdev_new(TYPE_EMMC);
            qdev_prop_set_drive_err(card, "drive", blk_by_legacy_dinfo(disk),
                                    &error_fatal);
            qdev_realize_and_unref(card, qdev_get_child_bus(msdc, "sd-bus"),
                                   &error_fatal);
        }
        DeviceState *touch = qdev_new("amaro-touch");
        DeviceState *tcon = qdev_new("amaro-hwtcon");
        object_property_set_link(OBJECT(touch), "ram", OBJECT(ms->ram), &error_fatal);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(touch), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(touch), 0, 0x1001e000);
        sysbus_mmio_map(SYS_BUS_DEVICE(touch), 1, 0x11000180);
        sysbus_mmio_map(SYS_BUS_DEVICE(touch), 2, 0x1000b000);
        sysbus_connect_irq(SYS_BUS_DEVICE(touch), 0, qdev_get_gpio_in(gic, 86));
        sysbus_connect_irq(SYS_BUS_DEVICE(touch), 1, qdev_get_gpio_in(gic, 117));
        object_property_set_link(OBJECT(tcon), "ram", OBJECT(ms->ram), &error_fatal);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(tcon), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(tcon), 0, 0x14000000);
        sysbus_connect_irq(SYS_BUS_DEVICE(tcon), 0, qdev_get_gpio_in(gic, 172));
        sysbus_connect_irq(SYS_BUS_DEVICE(tcon), 1, qdev_get_gpio_in(gic, 184));
        sysbus_connect_irq(SYS_BUS_DEVICE(tcon), 2, qdev_get_gpio_in(gic, 183));
        DeviceState *deadline = qdev_new(TYPE_AMARO_BOOT_DEADLINE);
        object_property_add_child(OBJECT(ms), "boot-deadline", OBJECT(deadline));
        sysbus_realize_and_unref(SYS_BUS_DEVICE(deadline), &error_fatal);
    } else {
        /* Private development peripheral, deliberately outside HWTCON. */
        DeviceState *epd = qdev_new(TYPE_INKLAB_EPD);
        object_property_set_link(OBJECT(epd), "framebuffer-memory",
                                 OBJECT(ms->ram), &error_fatal);
        qdev_prop_set_uint64(epd, "ram-base", AO5_RAM);
        qdev_prop_set_uint32(epd, "width", 1272);
        qdev_prop_set_uint32(epd, "height", 1696);
        sysbus_realize_and_unref(SYS_BUS_DEVICE(epd), &error_fatal);
        sysbus_mmio_map(SYS_BUS_DEVICE(epd), 0, 0x090c0000);
        sysbus_connect_irq(SYS_BUS_DEVICE(epd), 0, qdev_get_gpio_in(gic, 176));
    }

    /* Optional InkLab-only reset ROM. Without -bios keep the diagnostic
     * direct ELF boot path and the unpopulated qtest machine. */
    if (ms->firmware) {
        if (!el2 || ms->kernel_filename || ms->initrd_filename || ms->dtb) {
            error_report("AO5 -bios requires amaro32 without direct boot files");
            exit(1);
        }
        g_autofree char *path = qemu_find_file(QEMU_FILE_TYPE_BIOS, ms->firmware);
        MemoryRegion *rom = g_new0(MemoryRegion, 1);
        memory_region_init_rom(rom, NULL, "ao5.reset", 64 * KiB,
                               &error_fatal);
        memory_region_add_subregion(mem, 0, rom);
        if (!path || load_image_mr(path, rom) <= 0) {
            error_report("AO5 cannot load reset ROM (1..65536 bytes)");
            exit(1);
        }
        boot.firmware_loaded = true;
    }

    boot.loader_start = AO5_RAM;
    boot.ram_size = ms->ram_size;
    boot.psci_conduit = QEMU_PSCI_CONDUIT_SMC;
    arm_load_kernel(ARM_CPU(first_cpu), ms, &boot);
}

static void amaro_init(MachineState *ms)
{
    amaro_setup(ms, false);
}

static void amaro32_init(MachineState *ms)
{
    /* The simulation's EL2 stub drops into AArch32 SVC on the A53. */
    amaro_setup(ms, true);
}

static void amaro_class_init(MachineClass *mc)
{
    mc->desc = "InkLab Paperwhite AO5 development board";
    mc->init = amaro_init;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a53");
    mc->default_ram_id = "amaro.ram";
    mc->default_ram_size = GiB;
    mc->default_cpus = mc->max_cpus = 2;
    mc->no_floppy = true;
    mc->no_cdrom = true;
}

DEFINE_MACHINE("amaro", amaro_class_init)

static void amaro32_class_init(MachineClass *mc)
{
    amaro_class_init(mc);
    mc->desc = "InkLab Paperwhite AO5 with EL2 for ARM32 handoff";
    mc->init = amaro32_init;
}

DEFINE_MACHINE("amaro32", amaro32_class_init)
