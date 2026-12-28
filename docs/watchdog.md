# Watchdog rehearsal in QEMU

The [one-attempt boot trial](boot-once.md) covers autonomous resets during CPU sleep, a busy loop and normal reading. The [saved AO5 evidence](watchdog-map.md) documents the observed stock service interval. This page describes the separate Mac-supervised retry test.

The Mac supervisor can restart a stalled **virtual CPU** in the same diskless VM. This exercises a bounded retry policy. The AO5 simulator has no model of the physical watchdog. This result leaves physical reboot, recovery and flashing unverified.

## Run the check

From Zero's root, use the local AO5 simulator, saved device tree and installed Rust ARM targets. These commands do not require firmware images or a connected device.

```sh
CARGO_TARGET_DIR=target/watch-test python3 -m qemu.watchdog
CARGO_TARGET_DIR=target/watch-test python3 qemu/test_watchdog.py -v
```

The supervisor builds a temporary copy of the [entry diagnostic](../qemu/entry_probe.rs) with one test hook. After the standard ARM32 checks pass, the hook increments a boot counter in scratch RAM. On selected attempts it publishes a waiting marker and loops without completing. This counter intentionally survives QEMU's warm reset. The VM starts without a network interface or disk, and the supervisor checks the block inventory.

| Injected condition | Expected outcome | Observed boot generations | Resets |
|---|---|---|---|
| Healthy | Completes on first attempt | 1 | 0 |
| First attempt stalls | Completes on second attempt | 1, 2 | 1 |
| Every attempt stalls | Stops after three expired attempts | 1, 2, 3 | 2 |

The supervisor reads QEMU's instruction counter over QMP. With TCG `-icount shift=0`, each executed guest instruction contributes one virtual nanosecond. A stalled attempt expires after 20 million instructions, or 20 ms on this synthetic clock. Polling may observe expiry after the threshold. The budget tests progress in a busy loop and does not measure hardware seconds. A guest halted in a wait instruction may stop advancing this counter. A separate five-second host deadline bounds monitor communication per case. Losing contact fails the check.

On expiry the supervisor pauses the VM and issues `system_reset`. It requires a host-driven QMP RESET event and verifies the CPU is paused at its initial 64-bit entry point with the old marker cleared. After resuming, a new ARM32 attempt must report the next boot generation, a successful probe result and the expected stack pointer. The third consecutive expiry stops the VM and verifies it remains stopped before quitting. No storage image, network adapter or physical watchdog is used.

## What remains unknown

The [saved hardware evidence](../qemu/native-peripherals.md) identifies the TOPRGU controller and firmware registration. The stock Linux log reports a 31-second watchdog serviced about every 15.5 seconds. The log does not establish who owns it at handoff, the remaining timeout, reset destination or whether the device would recover from a stalled replacement kernel. The synthetic interval deliberately bears no relationship to that timeout. The Mac supervisor is the only component requesting resets in this test.
