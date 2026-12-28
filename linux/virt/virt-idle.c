// SPDX-License-Identifier: GPL-2.0-only
/*
 * QEMU virt supplies no PSCI idle states. Both paths use architectural
 * WFI. The second entry lets the 5.15 cpuidle core freeze timekeeping
 * during s2idle. Linux reserves index zero for the safe fallback.
 */
#include <linux/cpuidle.h>
#include <linux/init.h>
#include <linux/of.h>
#include <asm/cpuidle.h>

static struct cpuidle_driver zero_idle = {
	.name = "zero-virt",
	.states = {
		ARM_CPUIDLE_WFI_STATE,
		{
			.name = "WFI-s2idle",
			.desc = "WFI with frozen s2idle tick",
			.enter = arm_cpuidle_simple_enter,
			.enter_s2idle = arm_cpuidle_simple_enter,
			.exit_latency = 2,
			.target_residency = 2,
		},
	},
	.state_count = 2,
	.safe_state_index = 0,
};

static int __init zero_idle_init(void)
{
	if (!of_machine_is_compatible("linux,dummy-virt") || cpuidle_get_driver())
		return 0;
	return cpuidle_register(&zero_idle, NULL);
}
late_initcall(zero_idle_init);
