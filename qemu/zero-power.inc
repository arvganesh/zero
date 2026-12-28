/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Host-only inputs for the private simulator. No guest interface or arbitrary
 * register access. State zero restores the original model before restart. */
#include "qapi/error.h"
#include "qapi/visitor.h"

static const struct {
    bool external;
    uint8_t charger;
    uint8_t sensor;
} zero_power_states[] = {
    { false, 0,    0 },  /* unplugged */
    { true,  0,    0 },  /* plugged in but discharging */
    { true,  1,    0 },  /* charging */
    { true,  0x0f, 0 },  /* full */
    { true,  0x10, 0 },  /* charger temperature alert */
    { true,  1,    7 },  /* missing sensor overrides charging */
};

static void zero_power_set(Object *obj, Visitor *v, const char *name,
                           void *opaque, Error **errp)
{
    BD71828State *s = BD71828(obj);
    uint32_t index;

    if (!visit_type_uint32(v, name, &index, errp)) {
        return;
    }
    if (index >= ARRAY_SIZE(zero_power_states)) {
        error_setg(errp, "Unknown simulated power input");
        return;
    }
    s->regs[BD71828_REG_CHG_STATE] = zero_power_states[index].charger;
    s->regs[BD71828_REG_BAT_TEMP] = zero_power_states[index].sensor;
    bd71828_vbus(s, 0, zero_power_states[index].external);
}

static void zero_power_get(Object *obj, Visitor *v, const char *name,
                           void *opaque, Error **errp)
{
    BD71828State *s = BD71828(obj);

    for (uint32_t i = 0; i < ARRAY_SIZE(zero_power_states); i++) {
        if (s->regs[BD71828_REG_CHG_STATE] == zero_power_states[i].charger &&
            s->regs[BD71828_REG_BAT_TEMP] == zero_power_states[i].sensor &&
            s->regs[BD71828_REG_DCIN_STAT] == zero_power_states[i].external &&
            s->vbus_present == zero_power_states[i].external) {
            visit_type_uint32(v, name, &i, errp);
            return;
        }
    }
    error_setg(errp, "Power model outside test states");
}
