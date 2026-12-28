# One-attempt ARM32 boot in QEMU

Zero's simulated reset ROM can try an ARM32 diagnostic once and return to a known reader after a stalled start. The test also covers a reset during ordinary reading. **Physical recovery remains unverified.** The independent reset source, ROM and RAM ownership in this experiment exist only in QEMU. The Kindle has no demonstrated equivalent.

The [retained RAM test](slot-restore.md) separately verifies that the simulated ROM can reinstall a full reader from a second copy, including after a reset halfway through copying.

## Run

From the Zero root, use the [current amaro32 emulator](../qemu/README.md) with its boot deadline device. The tests compile the Rust decision code and run with a public device-tree fixture. The second command uses the saved AO5 tree and three sample books.

```sh
python3 -m unittest -v qemu.test_boot_once qemu.test_watchdog_map
python3 -m qemu.boot_once_trial
```

Both use fresh private files on the Mac. They attach no block device, USB interface or network adapter. No stock image or Kindle connection is needed. See `boot_once` in the [readiness report](zero-readiness.json) for the build digests, timing budgets, observed boot counts and outcomes.

## How a failed attempt is abandoned

1. QEMU provides a read-only [EL2 reset ROM](../qemu/boot_once_rom.rs), the regular diskless reader ELF, a device tree, a book shelf and a separate [ARM32 startup diagnostic](return-trial.md). The test seeds a single request in private guest RAM before starting the CPU.
2. The ROM reads the four-word request, invalidates its first word, orders the remaining writes and reads back the entire record. The [decision code](../qemu/boot_once.rs) selects the trial only after confirming the request is cleared. It checks the tag, complement fields and the CRC-32 of the full fixed-size trial window. An absent, torn, uncleared or mismatched request selects the existing reader. CRC detects accidental corruption and provides no authentication.
3. The healthy diagnostic checks its caller context and the handoff. It then continues into the reader. If the trial hangs, an independent QEMU timer requests a guest reset. On the next entry the request is empty, so the ROM starts the reader directly. No code in the failed guest has to report the error or ask for a reboot.
4. The [observer](../qemu/boot_once_trial.py) checks the watchdog action, guest reset reason and device counter. It also checks the consumed request, ROM decision history, ARM32 stack marker, reader console, terminal fault area and storage trace. It never issues a reset command. An unexpected reset, missing event or timeout fails the test.

The fixed trial entry is `0x45800000`. The CRC covers its 80 KiB code and constants window including padding. The [ELF audit](../qemu/return_elf.py) checks the independently linked image before flattening. The normal reader starts at `0x40008000`. The request at `0x40007000` sits outside all loaded guest images. Scratch words after it describe observed decisions and cannot select a destination. No address or length is taken from the request.

## Cases

| Condition | Required evidence | Guest resets |
|---|---|---|
| No request | Direct reader, unused trial stack | 0 |
| Torn request | Reject missing footer, clear record | 0 |
| Corrupted trial | Reject one changed image byte before entry | 0 |
| Valid request | Complete the startup diagnostic, continue to reader | 0 |
| First instruction waits for interrupt | Observe the CPU just after WFI with no diagnostic stack, then direct reader | 1 |
| Busy loop after validation | Observe the exact looping instruction, return marker and three saved results, then direct reader | 1 |
| Deadline after page two | Open a book and advance before reset, then observe a second full reader startup from Home | 1 |

All seven cases require Home, reading, standby, wake and a clean exit after the final selection. The late reset uses an ephemeral shelf. It verifies reinitialization of the reader and peripherals. Durable reading progress has separate [journal tests](journal.md).

## Limits

The [timer](../qemu/hw/arm/amaro.c) uses QEMU virtual time, independent of guest instruction progress. It is disabled by default. The tests use `amaro-boot-deadline.once=on` so the timer expires only once per VM. Normal controls use 31 virtual seconds. Stall tests use one second and the late expiry uses three. These are test inputs. The [recorded stock timeout](watchdog-map.md) establishes no deadline at handoff.

The model contains no MediaTek watchdog registers, secure firmware, power control or physical reset wiring. QEMU preserves the cleared request across a warm reset and reloads the guest images. The ROM cannot restore stock firmware or guarantee recovery from a lost RAM supply, a corrupted fallback image or a failure of the reset source. A physical deployment still requires an independently available restore mechanism and a reversible native boot on the exact device.
