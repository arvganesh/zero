# Resetting the ARM loader while it copies Zero

**All six simulated interruptions returned to archived Linux and mounted both volumes.** The timer expired while the ordinary [ARM loader](dispatch-return.md) was running. The [results](flight-return.json) include a separate stock-only control. The earlier forced stop used a different loader binary. These six runs all use the same loader and reader hashes as the earlier successful launch.

## What was in RAM when reset was reported

Counts are bytes copied in each destination. The deadline is measured on the virtual clock. The final column measures how long the Mac waited for stock startup after collecting the RAM samples. The stock-only control starts its clock when QEMU is launched.

| Trial | Virtual deadline | Kernel | Device tree | Library | Host wait |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stock only | — | — | — | — | 120.554 s |
| Kernel, slow clock | 30 ms | 1,508,264 | 0 | 0 | 118.060 s |
| Before copying | 80 ms | 0 | 0 | 0 | 12.970 s |
| Kernel | 480 ms | 1,496,088 | 0 | 0 | 13.083 s |
| Device tree | 507.2 ms | 3,145,728 | 46,008 | 0 | 13.162 s |
| Library | 513.6 ms | 3,145,728 | 86,144 | 363,776 | 13.796 s |
| All copied, result still empty | 640 ms | 3,145,728 | 86,144 | 839,680 | 10.853 s |

The [runner](../qemu/flight_return.py) uses single-threaded TCG with instruction counting. The control and slow run use shift 0, one virtual nanosecond per instruction. The remaining cases use shift 4, sixteen nanoseconds per instruction. Exact byte counts and host waits can change on replay. The required phase stays fixed. These deadlines cannot be used to configure the physical watchdog.

The [observer](../qemu/flight_copy.py) reads all three RAM windows immediately after the emulator reports reset. It checks for a source prefix, untouched fill and zero padding. Writes can leave no visible change when a word already equals the fill pattern. The observer preserves a range of possible byte counts and rejects any range that leaves the phase uncertain. The CPU may have resumed stock execution before the observer samples RAM. This establishes the surviving bytes, without identifying the precise instruction at reset.

Each case required an empty completion record, unchanged loader and source package, an unanswered launch request, one timer expiration and one guest reset. The Mac selected the first launch and issued no reset. There was no traced card access by Zero. Archived 5.20.3 then reached the [stock control](stock-geometry.md) with ten partitions, init, the user volume and dm-0. Only p10 received stock writes in the disposable overlay. Every base disk retained its checksum. Both existing reservation and waveform warnings remain.

## Why the stock control matters

A first 75-second host timeout expired during stock startup. The stock-only run above also needed more than 75 seconds. The 210-second host limit leaves the guest deadline unchanged. An earlier run reached dm-0 but failed a check that assumed all MMC messages precede init. Neither preliminary run counts toward the six results.

In the nearby 5.20.3.0.1 kernel sources, `init/main.c` lines 1428–1440, 1512–1540 and 1625–1635 show the initramfs path and synchronization of registered asynchronous work. The MMC rescan uses delayed work in `drivers/mmc/core/host.c` lines 610–632 and `drivers/mmc/core/core.c` lines 1409–1420 and 2266–2278. The [serial validator](../qemu/stock_geometry.py) checks each branch separately and requires both init and partition discovery before loop setup. All four MMC milestones preceded init in each of the seven recorded boots. Generated tests exercise the other four possible positions. This source comparison does not establish the installed firmware's exact code.

## Replay offline

Follow the [private setup](boot-watch.md#replay-offline) for the original 8 MiB model and inputs. Allow several minutes and at least 3 GiB free after the build. The last two commands can also check the saved evidence without the emulator.

```sh
python3 -m qemu.flight_return --qemu "$ZERO_WATCH_QEMU"
python3 -m unittest -v qemu.test_flight_copy qemu.test_flight_return
python3 tests/test_release_evidence.py -v
```

The [4 MiB comparison](capacity-return.md) repeats the kernel case with the measured boot area capacities. Both setups start from host-selected RAM and stop before Kindle Home. Neither tests physical power loss, a write to flash, a native boot selector or independent recovery on 5.20.3.0.2.
