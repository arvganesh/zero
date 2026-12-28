/*
 * InkLab synthetic EPD display sink — public interface.
 *
 * SPDX-License-Identifier: MIT
 * Copyright (c) 2026 InkLab contributors
 */

#ifndef HW_DISPLAY_INKLAB_EPD_H
#define HW_DISPLAY_INKLAB_EPD_H

#include "hw/sysbus.h"
#include "qom/object.h"

#define TYPE_INKLAB_EPD "inklab-epd"
OBJECT_DECLARE_SIMPLE_TYPE(InklabEpdState, INKLAB_EPD)

/* register offsets (multiply by 4 to get byte address) */
enum {
    INKLAB_EPD_REG_FB_ADDR_LO   = 0x00 >> 2,
    INKLAB_EPD_REG_FB_ADDR_HI   = 0x04 >> 2,
    INKLAB_EPD_REG_FB_SIZE      = 0x08 >> 2,
    INKLAB_EPD_REG_CONTROL      = 0x0C >> 2,
    INKLAB_EPD_REG_STATUS       = 0x10 >> 2,
    INKLAB_EPD_REG_WIDTH        = 0x14 >> 2,
    INKLAB_EPD_REG_HEIGHT       = 0x18 >> 2,
    INKLAB_EPD_REG_SYNTHETIC_NS = 0x1C >> 2,
    INKLAB_EPD_REG_TICKS        = 0x20 >> 2,
    INKLAB_EPD_REG_COUNT        = 0x24 >> 2,
};

/* CONTROL bits */
#define INKLAB_EPD_CTRL_SUBMIT     (1u << 0)
#define INKLAB_EPD_CTRL_IRQ_EN     (1u << 1)
#define INKLAB_EPD_CTRL_IRQ_CLR    (1u << 2)

/* STATUS bits */
#define INKLAB_EPD_STAT_BUSY       (1u << 0)
#define INKLAB_EPD_STAT_IRQ_PEND   (1u << 1)

#endif /* HW_DISPLAY_INKLAB_EPD_H */
