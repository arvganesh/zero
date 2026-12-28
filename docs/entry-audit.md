# Isolated ARM32 entry audit

The [entry audit](../qemu/entry_audit.py) runs a small diagnostic on the simulated AO5 board. It checks the compiled memory layout and observes CPU registers and modeled device traffic through successful and failed runs. This evidence is limited to the simulator. The diagnostic overlaps the running Kindle kernel and has no physical return or recovery path.

The separate [return trial](return-trial.md) exercises the same validation code as a callable diagnostic in a different simulated RAM window. The reset-entry probe described here still parks the CPU.

## Run on the Mac

Use the [AO5 simulator prerequisites](../qemu/README.md), the local Rust ARM32 and AArch64 bare-metal targets, the Amaro QEMU binary and the previously saved AO5 device tree. Run from the Zero project root.

```sh
CARGO_TARGET_DIR=target/entry-audit python3 -m qemu.entry_audit
CARGO_TARGET_DIR=target/entry-audit python3 qemu/test_entry.py -v
```

The first command prints JSON and removes the temporary diagnostic binaries, local tree copies and logs. The second also tests malformed ELF inputs, additional rejected CPU and tree arguments, missing trace evidence and an unresponsive monitor. No physical device, stock firmware image, network or disk image is used.

A caller can pass a fresh, private temporary directory to `qemu.entry_audit.run(folder, qemu, dtb)`. The caller owns cleanup. The returned dictionary contains hashes of the compiled diagnostic variants, load intervals, stack bounds and observations for each case. It excludes the private tree, full register dumps and raw QEMU logs. A missing observation or failed check raises an exception. The report always sets `hardware_ready` to false.

## Evidence

The [probe](../qemu/entry_probe.rs) shares Zero's ARM32 entry checks and device tree parser. It validates the captured tree and 13 MHz counter, then waits with a result in registers. It contains no reader, storage or panel drivers. Each diagnostic ELF must have its ARM32 entry at `0x40008000`, executable and read-only loads below `0x40014000`, and exactly one writable load. That load must be a 16 KiB zero-fill stack at `[0x40014000, 0x40018000)`. The validator checks the ELF program headers and the allocated stack section in all three builds before starting QEMU.

| Case | Required observation |
| --- | --- |
| Trace control | A separate simulator harness reads UART status once at `0x11002014`. The trace must contain exactly this 32-bit CPU0 read. |
| Success | The ordinary probe reports code 0 with the stack pointer restored to `0x40018000`. |
| Different CPU model or nonzero cluster | Code 2 with no stack setup. |
| High, Thumb or big-endian exception vectors, or data cache already active | Code 3 with no stack setup. |
| Bad argument or bad DTB magic | Code 4 or 6 with a zero stack pointer, before stack setup. |
| Bad DTB version | Code 7 after stack setup. |
| Fault | A separate build executes an undefined ARM instruction after normal validation. Its register-only handler reports code 10. The audit checks the transition from supervisor to undefined mode, the saved supervisor stack pointer, and the faulting instruction at the exception return address minus four. |
| Timeout | A separate build sets a wait marker after successful validation and loops on a CPU wait instruction. The host must observe that marker for at least 200 ms without a completion marker while QMP remains responsive. The reported code 0 refers only to the completed validation step. |

Every case starts a fresh VM and checks that QEMU reports no attached block devices. Each non-control run requires an empty `memory_region_ops_*` trace. Missing or excessive trace files fail the audit. A five-second host deadline covers the QMP greeting, commands, register polling and quit request. A monitor outage, early exit or missing marker fails the audit even in the timeout case. The 200 ms interval is host observation time. It does not measure a hardware watchdog.

The trace covers modeled memory-region callbacks. It cannot prove behavior of absent devices, real MMIO, DMA, physical watchdog ownership or power sequencing. A quiet trace in this probe confers no such property on the full reader. See the [hardware prerequisites](../qemu/native-peripherals.md).

## Full reader startup

The ARM32 reader and isolated probe now call the [same validation function](../src/bin/entry_check.rs). The reader checks the initial CPU state, boot arguments and bounded DTB header before setting a stack pointer. To parse the tree it uses scratch space on the kernel stack growing down from `0x40400000`. The loader must already own that stack and the loaded program. Only after accepting the full tree and counter frequency does the reader install its normal exception vectors, clear BSS and start the scheduler.

The [AO5 memory checks](../src/bin/ao5_memory.rs) require the 1 GiB bank, the DTB and initrd reservations, matching chosen initrd bounds, and all ten named reserved regions. They reject overlapping, out-of-bank, dynamically allocated, nested and disabled regions. The table holds up to 128 ranges including the initrd and excluding the separately checked DTB reservation. The exact observed 86,016-byte reservation for the 86,144-byte tree is accepted while protecting the full 512 KiB DTB slot. The [tree walker](../src/bin/fdt.rs) rejects duplicate properties and sibling names, including empty nodes, and limits depth to 32 and active names to 384.

The [assembly guard](../src/bin/entry_guard.S) reads the CPU identification registers before using the tree. It requires an ARM Cortex-A53 (any variant and revision), zero in all three affinity fields, and long-descriptor translation support. It rejects inherited high vectors, Thumb or big-endian exception entry because Zero installs little-endian ARM vectors through VBAR. The checks use the saved [CPU observations](../qemu/ao5-hardware.md) and the ARM definitions in the locally archived 5.20.3 source, particularly `arch/arm/kernel/head.S` and `arch/arm/include/asm/{cputype,cp15}.h`. This assumes the loader permits the required register reads. It does not establish secondary CPU state or firmware ownership.

### Interrupt and shutdown routes

The [ARM32 validator](../src/bin/ao5_irq.rs) and [host check](../qemu/irq_map.py) require the observed two CPU descriptions and the PSCI 0.2 SMC method used by the shutdown path. The diskless launcher checks the tree before creating its guest snapshots. The emulator's card ROM and guest each check it independently. The fixed profile accepts unique phandles from 1 through 255 and rejects legacy aliases, disabled providers and extra routing directives. Both saved trees use 1 through 193. A different allocation requires a profile review.

| Source | Route in the saved tree | Interrupt ID |
| --- | --- | --- |
| Virtual timer | PPI 11 directly to GICv3 | 27 |
| Card, UART | System interrupt controller to GICv3 | 52, 56 |
| Touch | FocalTech pin 15 to pin controller, then system interrupt controller to GICv3 | 118 |
| Touch I²C controller | System interrupt controller to GICv3 | 149 |
| Display writeback, frame completion, release | System interrupt controller to GICv3 | 204, 216, 215 |

The card interrupt is identical across the two [saved board descriptions](../qemu/native-entry.md#where-the-emulator-differs-from-the-physical-pw7). The physical capture identifies `falcon_blk`. The stock emulator tree names `mediatek,mt8518-mmc` followed by `mediatek,mt8516-mmc`. The routing check accepts exactly these two descriptions, reporting them separately under `storage_binding`. The physical comparison still requires Falcon. Neither description establishes controller ownership or write support.

These are controller interrupt IDs. The Linux IRQ numbers can differ. The emulator connects simulated peripheral lines directly to its GIC. This test cannot validate physical interrupt polarity, the MediaTek system interrupt controller, or a real power-off.

### Rejected handoffs

In the [diskless rehearsal](../qemu/handoff_trial.py) the Mac runs the same reader ELF and shelf in 30 rejection cases. [Eight](iova.md) change one display DMA connection or port while preserving the memory and interrupt descriptions. Seven alter the tree header or memory layout. [Nine more](../qemu/irq_trial.py) change one field each in the timer, CPU, controller or PSCI descriptions while preserving a valid memory map. Six use the original tree with different CPU register values supplied by a test trampoline. Each VM starts paused. QEMU puts nonzero words into BSS and the [terminal fault record](kernel.md#terminal-faults). The host verifies both words and snapshots the entire writable kernel window from `0x40200000` up to but excluding `0x40300000`, including padding. After rejection it verifies the stop marker, reason, stack pointer, identical writable bytes and an empty modeled MMIO trace. The stack is outside this comparison. These observations cannot detect a transient write that restored the same bytes. A timeout or VM exit without a rejection marker fails the test.

| Reader marker in R12 | Reason in R8 | Meaning |
| --- | --- | --- |
| `ZERR` | 1–6 | Invalid entry mode, CPU, exception or translation state, arguments, tree pointer or header. The reader has yet to set up a stack. |
| `ZERR` | 7 or 8 | Tree validation failed or the CPU reported a counter frequency other than 13 MHz. The reader has restored its stack pointer. |
| `STOP` | 9 | The interrupt controller redistributor stayed asleep for 16,384 polls. |
| `STOP` | 10 or 11 | The one-shot timer interrupt missed the 100 ms deadline or the independent 1,048,576-poll budget ran out. |
| `STOP` | 12 | An unexpected interrupt arrived during the startup test. |

These markers apply to the reader. The isolated diagnostic above uses its own result codes. Both reader failure paths wait for an external supervisor. Neither restores the stock kernel. The controller and timer cases occur after tree acceptance and can touch interrupt controller registers.

Run the headless tests using the synthetic AO5 tree and no private capture.

```sh
python3 -m unittest -v qemu.test_handoff_trial qemu.test_startup_wait qemu.test_irq_map qemu.test_irq_trial
```

The [timer tests](../qemu/test_startup_wait.py) isolate the real assembly handshake and inject a stuck controller, a missing interrupt, a frozen counter, a rollover and an unexpected interrupt. They also check the normal timer interrupt. An individual register transaction that never returns cannot be bounded by a software loop.
