/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Reuse the amaro32 test device for one reader session. The generated
 * include contains the same sector and flush implementation as amaro.c. */
#include "hw/core/sysbus.h"
#include "hw/core/qdev-properties-system.h"
#include "qemu/option.h"
#include "system/blockdev.h"
#include "system/block-backend.h"
#include "amaro-journal.inc"

static void zero_journal_attach(MachineState *ms)
{
    DriveInfo *store = drive_get(IF_PFLASH, 0, 0);
    DeviceState *dev;

    if (!store) {
        return;
    }
    dev = qdev_new(TYPE_AMARO_JOURNAL);
    object_property_add_child(OBJECT(ms), "journal", OBJECT(dev));
    qdev_prop_set_drive_err(dev, "drive", blk_by_legacy_dinfo(store),
                            &error_fatal);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, 0x110ff000);
}
