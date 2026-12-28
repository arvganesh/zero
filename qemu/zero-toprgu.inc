/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Single-stage deadline experiment for an isolated MT8113 QEMU instance.
 * Loaded on a rising enable or a reload, never on an ordinary mode update.
 * Cold device reset clears the countdown. Only the first simulated boot
 * can have an inherited budget. No claim about physical IRQ/ATF behavior.
 */
#include "system/watchdog.h"
#include "qemu/error-report.h"

static void zero_rgu_record(MT8113State *s, const char *op, uint32_t off, uint32_t value)
{
    qemu_log("zero_rgu %s %" PRIu64 " %" PRId64 " %x %x %" PRIu64 "\n",
             op, s->zero_rgu_resets, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL),
             off, value, s->zero_rgu_due);
}

static void zero_rgu_expire(void *opaque)
{
    MT8113State *s = opaque;

    timer_del(&s->zero_rgu_timer);
    s->zero_rgu_fired = true;
    zero_rgu_record(s, "expired", 0, 0);
    s->zero_rgu_expired++;
    s->zero_rgu_due = 0;
    watchdog_perform_action();
}

static void zero_rgu_set(MT8113State *s, uint64_t ns)
{
    timer_del(&s->zero_rgu_timer);
    s->zero_rgu_due = 0;
    if (ns) {
        s->zero_rgu_due = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + ns;
        timer_mod_ns(&s->zero_rgu_timer, s->zero_rgu_due);
    }
}

static void zero_rgu_reset(MT8113State *s)
{
    uint32_t ms = ++s->zero_rgu_resets == 1 ? s->zero_rgu_left_ms : 0;

    /* Synthetic prior owner with 31 s configured. */
    if (ms > 31000) {
        error_report("Invalid initial virtual TOPRGU budget");
        exit(EXIT_FAILURE);
    }
    s->zero_rgu_fired = false;
    s->zero_rgu_period = 0;
    if (ms) {
        s->toprgu_regs[0] = 0x2200006d;
        s->toprgu_regs[1] = 0xf808;
        s->zero_rgu_period = 31000000000ULL;
    }
    zero_rgu_set(s, (uint64_t)ms * 1000000);
    zero_rgu_record(s, "reset", 0, ms);
}

static bool zero_rgu_write(MT8113State *s, uint32_t offset, uint32_t value)
{
    if (s->zero_rgu_due &&
        qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) >= s->zero_rgu_due) {
        zero_rgu_expire(s);
    }
    if (s->zero_rgu_fired) {
        zero_rgu_record(s, "late", offset, value);
        return false;
    }
    switch (offset) {
    case 0:
        if (!(value & 1)) {
            zero_rgu_set(s, 0);
        } else if (!(s->toprgu_regs[0] & 1)) {
            zero_rgu_set(s, s->zero_rgu_period);
        }
        break;
    case 4:
        if ((value & 31) != 8 || value > 0xffff || !(value >> 5)) {
            zero_rgu_record(s, "rejected", offset, value);
            return false;
        }
        /* ONE unit is 512 ticks at a nominal 32768 Hz. */
        s->zero_rgu_period = (value >> 5) * 15625000ULL;
        break;
    case 8:
        if (value != 0x1971) {
            zero_rgu_record(s, "rejected", offset, value);
            return false;
        }
        if (s->toprgu_regs[0] & 1) {
            zero_rgu_set(s, s->zero_rgu_period);
        }
        break;
    }
    zero_rgu_record(s, "write", offset, value);
    return true;
}

static void zero_rgu_init(MT8113State *s)
{
    timer_init_ns(&s->zero_rgu_timer, QEMU_CLOCK_VIRTUAL, zero_rgu_expire, s);
    object_property_add_uint64_ptr(OBJECT(s), "zero-rgu-deadline-ns", &s->zero_rgu_due,
                                   OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(OBJECT(s), "zero-rgu-expirations", &s->zero_rgu_expired,
                                   OBJ_PROP_FLAG_READ);
}
