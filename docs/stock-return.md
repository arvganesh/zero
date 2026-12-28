# Starting stock Linux after a Zero trial

**The Mac selects the next boot.** This experiment asks whether a separately started stock system can still mount its filesystems after Zero ran with its disk attached. Every test uses two fresh Bellatrix4 processes and one temporary disk. There is no boot menu or recovery program on the physical PW7.

The [same-VM reset trial](same-vm-reset.md) keeps one emulator process and its disk overlay alive across both stages.

## What the test does

The [host](../qemu/stock_return.py) generates a [PW7-size disk](stock-geometry.md) with the ten measured partition extents, archived 5.20.3 kernel and root filesystem, and a synthetic user volume. It computes SHA-256 over all 15,758,000,128 bytes. The emulator opens the base through a temporary overlay. Zero starts from RAM. The emulator supplies the CPU handoff, the saved tree and a sample library.

| First VM | Required observation before the host stops it |
| --- | --- |
| Conflicting device tree | A new reservation occupies the last page of the display output. Both validators reject it. The ARM32 guest reports code 7 before peripheral access. |
| First instruction stalls | The host replaces four bytes at the entry of a disposable copy of Zero with a branch to itself. Three checks see the virtual CPU running at `0x46008000`. Silence alone cannot pass this check. |
| Working reader | Open by touch, turn to page 2, bookmark, sleep, wake by touch and switch to night mode. The test compares seven rendered frames. The host stops the VM while the reader is running, without asking it to exit. |

For each case the host checks the base file identity and hashes the entire disk again **before** starting stock. A changed or replaced disk stops the test. A new emulator process then starts the archived U-Boot with the same raw base and its own fresh overlay. The stock test checks the kernel read, ARM32 entry, ten partitions, init, user mount and dm-0 mount. It verifies the original base again on exit.

The reader has no card task. A [bus trace](../qemu/idle_card.py) checks both controller windows and block operations. Two writes initialize the emulator's snapshot. The trace excludes those two specific operations, then rejects further storage traffic. A separate control runs with the CPU stopped. It reads, writes and rereads a sector on another blank virtual disk and verifies the overlay absorbed the change. The test fails if the trace misses any of those operations.

## Kernel loss and repair

A separate [repair test](../qemu/stock_repair.py) starts with a newly generated disk and saves its entire 13,631,488-byte p1 to an owner-only temporary file. This includes the 10,658,807-byte archived boot image and the remaining 2,972,681 bytes of the partition. The test creates a second disk with p1 empty. It removes the original test disk before trying to start the damaged copy.

| Stage | Observed result |
| --- | --- |
| Missing kernel | Archived U-Boot read the first 512-byte sector of p1 and reported `invalid fdt header`. No Linux entry or guest block writes appeared during the observation. |
| Damaged backup control | A change to the last byte of the saved partition passed the boot-image structure check. The full partition checksum rejected it. |
| Reconstruction | The Mac created a third disk from the damaged disk plus the retained p1. Both GPT copies validated. The complete 15,758,000,128-byte SHA-256 matched the original before boot. |
| Stock startup | Linux mounted the generated user volume and dm-0. The observed block writes went to p10 in the temporary overlay. The disk still matched its original digest after shutdown. |

The [recorded result](stock-repair.json) describes one early failure and one host-assisted reconstruction. The test watches for two seconds after the header error unless the VM terminates first. It cannot establish long-term fallback behavior. The private boot0 and boot1 copies contain no bytes from p1. The experiment assumes access to a full p1 backup and the remaining disk even when Linux cannot start. Neither capability has been established for this PW7.

## Memory boundaries

This [high RAM](high-ram.md) build uses the Bellatrix media pipeline (MDP). It places the reader entry at `0x46008000`, frames at `0x46800000`, display staging at `0x47000000` and MDP output at `0x47400000`. The kernel leaves the 4 MiB output window unmapped in the reader and driver CPU address spaces. The [translation check](../src/bin/high_map.rs) permits the three MDP register pages only for the display task. A [fault test](../qemu/test_high_mdp_guest.py) injects seven incorrect mappings.

Bellatrix4 installs boot arguments at `0x40000100` and its CPU handoff at `0x40001000` before starting the CPU. The host allows those two preload regions in the first 48 MiB. It then checks the entire bank, including those regions, at the observation points. The library, tree, immutable code and journal are also checked. A transient modification undone between observations could go undetected.

The emulator enters a short test launcher at `0x44e00000`. That address lies inside the simulated panel workspace. The launcher runs once, before display setup. Nothing returns to it. Restarting the host process supplies a new launcher. Physical firmware would have to provide its own verified boot and recovery mechanism.

## Repeat offline

Use the local [stock test prerequisites](stock-geometry.md#repeat-on-this-mac), the saved AO5 hardware tree and memory map, and the ARM32 reader toolchain. Run from the project root. No private disk dump, Kindle connection, mount command or administrator privileges are needed.

```sh
export ZERO_BELLATRIX_QEMU="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m qemu.stock_return --qemu "$ZERO_BELLATRIX_QEMU"
python3 -m unittest -v qemu.test_stock_return qemu.test_idle_card qemu.test_high_mdp_guest
```

Set `ZERO_TEST_STOCK_RETURN=1` to include the full three-pair trial in the unit test run. The [combined rehearsal](readiness.md) with `--stock-return --stock-geometry` also compares every stock result with an independently generated formatted control.

The separate repair test needs 4 GiB of free temporary space and the archived inputs. It creates sparse files, accepts no user disk path, and never starts Zero or opens a Kindle. The test harness supplies no commands to U-Boot.

```sh
python3 -m qemu.stock_repair --qemu "$ZERO_BELLATRIX_QEMU"
ZERO_TEST_STOCK_REPAIR=1 python3 -m unittest -v qemu.test_stock_repair
```

## Limits on the result

The reported device runs 5.20.3.0.2. The model starts at archived 5.20.3 U-Boot and stops shortly after mounting dm-0. The [later comparison](capacity-return.md) uses the physical capacity of 4 MiB per boot area. This model reports 8 MiB. The captured tree exceeds its own recorded reservation by 128 bytes. The host checks a larger tree slot and avoids named Linux kernel ranges. A live memory allocator has not granted these pages to Zero.

A new VM discards peripheral state, RAM and the old overlay. This cannot test a warm handoff, physical power loss, automatic fallback, restoration of damaged partitions or the stock Home screen. The trial contributes zero bytes to the owner's backup. Independent recovery and a reversible native boot still need physical evidence.
