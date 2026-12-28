# Keeping Zero alive in standby

The [previous simulation](msdc-trial.md#return-from-zero-with-the-corrected-map) reset a working reader six seconds after launch. The new ARM32 profile, `sim-toprgu`, survived a quiet confirmation screen and 35 seconds of standby. It also let the timer expire when the foreground reader froze.

**This profile runs only in the simulator.** The measured deadline belongs to an experimental model of the MediaTek watchdog. The PW7's actual remaining time, service owner, reset routing and recovery path remain unknown. Keep the physical partitions unchanged.

## When Zero services the timer

The simulator starts with a 31-second timer and six seconds remaining. It supplies a 32-byte opt-in record before the ELF in the read-only launcher page. This is a test convention. It cannot authenticate firmware or establish ownership on a physical board.

The reader reports Home after the display transfer and checkpoint succeed. The [supervisor](../src/bin/inherited.rs) requires the exact record and a matching running timer before issuing the first reload. Later service opportunities occur at Home and when the foreground reader requests a timed input wait. The supervisor checks the elapsed counter and re-reads the record, mode and length before each reload. It never sets the mode, length, interrupt routing or reset configuration. A bad record, changed configuration, backwards clock or elapsed period permanently stops service for that boot.

The reader's timed waits are capped at one second. The original inactivity deadline still governs standby. Interrupts alone cannot reload the timer. Standby here means that the reader is waiting for input with a stored screen. The simulation does not establish physical suspend, battery drain or charging behavior. A broken foreground loop that still requests input can appear healthy.

## Observations

These are individual [recorded cases](inherited-trial.json). All times use the simulator's virtual clock, measured from launch.

| Case | Reloads by Zero | Observation |
| --- | ---: | --- |
| Timer off | 0 | Two configuration reads, no writes |
| Missing opt-in record | 0 | No timer access |
| Corrupted opt-in record | 0 | No timer access |
| Reading and standby | 4 | User-confirmed restart at 54.554 s |
| Frozen reader | 2 | Expiry at 46.541 s after a final reload at 15.531 s |
| Failed first display | 0 | Expiry at 6.004 s before Home |

The first three controls stopped under observation before expiry. The healthy case spent 17 seconds on a confirmation screen, opened a book, turned a page, bookmarked it, switched themes and waited on the standby screen. The first tap on wake cancelled the pending restart. A new confirmation was required. The observer checked 14 display transfers and 22 touch transfers.

The frozen case used a separate test binary. Three observations found the program counter on the same infinite loop while virtual time advanced. The display case used the ordinary reader binary with a simulated busy display bank before launch. Zero reported the failed transfer without claiming Home. The test sampled unchanged frame buffers and checked that no panel writes occurred before reset.

The [trace checker](../qemu/inherited_check.py) matches the CPU's register accesses to the timer model's records, reconstructs the UART output and checks the first service against the Home confirmation. The guest waits 195 million ticks between eligible reloads. This QEMU version rounds the period of a 13 MHz counter down to 76 ns in `target/arm/cpu.c`. The minimum guest interval therefore corresponds to 14.82 seconds on the model clock. The last healthy interval measured 14.925 seconds.

## Stock startup after reset

Two early display-failure attempts missed the original 42-second cutoff after system mount. In the second attempt Linux was still advancing. The user store mounted at 46.538 Linux seconds and the watchdog worker ran at 47.027 seconds. Neither attempt counts as a successful late boot. The longer display case requires four periodic Linux watchdog reloads and at least 66 seconds of observation after system mount. Other trials keep their original two-reload and 35-second checks.

In the longer display run, stock Linux mounted the user store at 48.201 Linux seconds and reported `sys99` at 59.15 seconds. The fourth periodic reload followed at 62.483 seconds. The observer stopped 66.008 virtual seconds after the system mount. This explains why the shorter window can miss a late startup. It cannot establish how the two interrupted attempts would have ended.

All three recorded returns reached the stock service milestone, with matching system volume transfers and no host reset. The first five cases and the longer display run used separate instances of the generated base disk. Each base matched its initial digest at the end of its run. No test verified the stock Home screen or the physical reset destination.

Zero issued no guest block requests or storage-controller accesses. Each return used a fresh overlay on a generated disk with blank persistent volumes. Stock startup can discard [2 GiB across p5, p7 and p9](toprgu-return.md). A return to stock can change data even if Zero never writes the card. No real user area was copied or restored.

## Replay offline

The policy tests and published evidence checks need no connected reader.

```sh
mkdir -p target
rustc --edition 2024 --test -Dwarnings src/bin/inherited.rs -o target/inherited-tests
./target/inherited-tests
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_inherited_trial qemu.test_toprgu_return qemu.test_panel_watch
```

For a live simulation, use the [corrected Bellatrix4 build and local inputs](msdc-trial.md) with the private hardware capture and archived 5.20.3 stock files. The [runner](../qemu/inherited_trial.py) accepts the emulator path and creates its own card. Keep the raw traces, serial output and hardware trees private.

```sh
set -e
SOURCE="$(cat target/ao5-lab/build-dir)/src"
CORRECTED="$(python3 -m qemu.build_msdc --source "$SOURCE")"
python3 -m qemu.inherited_trial --qemu "$CORRECTED"
```
