/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Independent boot deadline and optional runtime checks for the disposable Bellatrix4 test machine.
 * No device registers, interrupts, firmware changes or physical watchdog.
 * QEMU consumes one attempt even when an early reset preempts the timer.
 */
#include "hw/core/sysbus.h"
#include "qemu/atomic.h"
#include "system/watchdog.h"
#include "qapi/visitor.h"

#define TYPE_ZERO_BOOT_WATCH "zero-boot-watch"
OBJECT_DECLARE_SIMPLE_TYPE(ZeroBootWatch, ZERO_BOOT_WATCH)

#define ZERO_WATCH_OFFSET 0x06400200
#define ZERO_WATCH_REQUEST UINT32_C(0x5152455a)
#define ZERO_WATCH_READY UINT32_C(0x5944525a)

struct ZeroBootWatch {
    SysBusDevice parent_obj;
    QEMUTimer timer;
    uint32_t *words;
    uint32_t nonce;
    uint64_t timeout_ns;
    uint64_t interval_ns;
    uint64_t last_check_ns;
    uint64_t pulses;
    uint32_t last_counter;
    bool retry;
    uint64_t resets;
    uint64_t arms;
    uint64_t acknowledgements;
    uint64_t expirations;
    uint64_t start_ns;
    uint64_t decision_ns;
    uint64_t reset_ns;
};

OBJECT_DEFINE_SIMPLE_TYPE(ZeroBootWatch, zero_watch, ZERO_BOOT_WATCH, SYS_BUS_DEVICE)

static bool zero_watch_pending(Object *obj, Error **errp)
{
    return timer_pending(&ZERO_BOOT_WATCH(obj)->timer);
}

static void zero_watch_now(Object *obj, Visitor *v, const char *name,
                           void *opaque, Error **errp)
{
    uint64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    visit_type_uint64(v, name, &now, errp);
}

static bool zero_watch_matches(ZeroBootWatch *s)
{
    uint32_t *w = s->words;

    /* The guest publishes the last word only after its first confirmed Home. */
    return le32_to_cpu(qatomic_load_acquire(&w[7])) == ZERO_WATCH_READY &&
           le32_to_cpu(qatomic_read(&w[6])) == ~ZERO_WATCH_READY &&
           le32_to_cpu(qatomic_read(&w[5])) == ~s->nonce &&
           le32_to_cpu(qatomic_read(&w[4])) == s->nonce &&
           le32_to_cpu(qatomic_read(&w[3])) == ~s->nonce &&
           le32_to_cpu(qatomic_read(&w[2])) == s->nonce &&
           le32_to_cpu(qatomic_read(&w[1])) == ~ZERO_WATCH_REQUEST &&
           le32_to_cpu(qatomic_read(&w[0])) == ZERO_WATCH_REQUEST;
}

/* Sample the EL0 event loop, never the IRQ handler. The counter commits
 * last, so a timer callback concurrent with publication can see two different
 * generations. Permit just one short resample of a torn counter pair. */
static bool zero_watch_progress(ZeroBootWatch *s)
{
    uint32_t *w = s->words + 8;
    uint32_t counter = le32_to_cpu(qatomic_load_acquire(&w[0]));
    uint32_t inverse = le32_to_cpu(qatomic_read(&w[1]));
    uint32_t delta = counter - s->last_counter;
    uint64_t now = s->last_check_ns;

    if (!counter || le32_to_cpu(qatomic_read(&w[2])) != s->nonce ||
        le32_to_cpu(qatomic_read(&w[3])) != ~s->nonce) {
        return false;
    }
    if (inverse != ~counter) {
        if (s->retry || now > INT64_MAX - 1000000) {
            return false;
        }
        s->retry = true;
        timer_mod_ns(&s->timer, now + 1000000);
        return false;
    }
    if ((s->pulses && (!delta || delta >= 0x80000000U)) ||
        s->interval_ns > INT64_MAX - now) {
        return false;
    }
    s->retry = false;
    s->last_counter = counter;
    s->pulses++;
    timer_mod_ns(&s->timer, now + s->interval_ns);
    return true;
}

static void zero_watch_expired(void *opaque)
{
    ZeroBootWatch *s = opaque;
    bool first = !s->acknowledgements;

    s->last_check_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    if (first) {
        s->decision_ns = s->last_check_ns;
    }
    if (!first || zero_watch_matches(s)) {
        if (!s->interval_ns || zero_watch_progress(s)) {
            if (first) {
                s->acknowledgements++;
            }
            return;
        }
        if (timer_pending(&s->timer)) {
            return;
        }
    }
    s->expirations++;
    watchdog_perform_action();
}

static void zero_watch_reset(DeviceState *dev)
{
    ZeroBootWatch *s = ZERO_BOOT_WATCH(dev);
    uint32_t *w = s->words;

    timer_del(&s->timer);
    s->resets++;
    s->reset_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    if (s->interval_ns && (!s->timeout_ns || s->interval_ns > INT64_MAX)) {
        error_report("Invalid Zero simulation interval or missing startup deadline");
        exit(EXIT_FAILURE);
    }
    if (s->resets != 1 || !s->timeout_ns) {
        return;
    }
    if (!w || !s->nonce || s->nonce == UINT32_MAX ||
        s->timeout_ns > INT64_MAX - s->reset_ns) {
        error_report("Invalid Zero simulation timeout or request");
        exit(EXIT_FAILURE);
    }
    /* The virtual CPUs are stopped during this initial reset. */
    memset(w, 0, s->interval_ns ? 48 : 32);
    w[1] = cpu_to_le32(~ZERO_WATCH_REQUEST);
    w[2] = cpu_to_le32(s->nonce);
    w[3] = cpu_to_le32(~s->nonce);
    w[0] = cpu_to_le32(ZERO_WATCH_REQUEST);
    s->start_ns = s->reset_ns;
    s->arms++;
    timer_mod_ns(&s->timer, s->start_ns + s->timeout_ns);
}

static void zero_watch_init(Object *obj)
{
    ZeroBootWatch *s = ZERO_BOOT_WATCH(obj);

    timer_init_ns(&s->timer, QEMU_CLOCK_VIRTUAL, zero_watch_expired, s);
    object_property_add_bool(obj, "pending", zero_watch_pending, NULL);
    object_property_add(obj, "now-ns", "uint64", zero_watch_now, NULL, NULL, NULL);
    object_property_add_uint64_ptr(obj, "resets", &s->resets, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "pulses", &s->pulses, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "last-check-ns", &s->last_check_ns, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "arms", &s->arms, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "acks", &s->acknowledgements, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "expirations", &s->expirations, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "start-ns", &s->start_ns, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "decision-ns", &s->decision_ns, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "reset-ns", &s->reset_ns, OBJ_PROP_FLAG_READ);
}

static void zero_watch_finalize(Object *obj)
{
    ZeroBootWatch *s = ZERO_BOOT_WATCH(obj);

    timer_del(&s->timer);
    timer_deinit(&s->timer);
}

static const Property zero_watch_properties[] = {
    DEFINE_PROP_UINT64("timeout-ns", ZeroBootWatch, timeout_ns, 0),
    DEFINE_PROP_UINT64("interval-ns", ZeroBootWatch, interval_ns, 0),
    DEFINE_PROP_UINT32("nonce", ZeroBootWatch, nonce, 0),
};

static void zero_watch_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->user_creatable = false;
    device_class_set_legacy_reset(dc, zero_watch_reset);
    device_class_set_props(dc, zero_watch_properties);
}

static void zero_watch_attach(MachineState *ms)
{
    DeviceState *dev = qdev_new(TYPE_ZERO_BOOT_WATCH);
    ZeroBootWatch *s = ZERO_BOOT_WATCH(dev);

    if (memory_region_size(ms->ram) >= ZERO_WATCH_OFFSET + 48) {
        s->words = (uint32_t *)((uint8_t *)memory_region_get_ram_ptr(ms->ram)
                                + ZERO_WATCH_OFFSET);
    }
    object_property_add_child(OBJECT(ms), "zero-watch", OBJECT(dev));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
}
