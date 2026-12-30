# The ARM32 Zero kernel

See the [implementation plan and synthetic QEMU checks](kernel-iteration.md) to test the scheduler and reader without a private device tree.

Run from the project directory with the [AO5 development machine](../qemu/README.md) and local device tree. The normal reader uses the same scheduler, memory maps and recovery policy as the diagnostic build. The diagnostic build adds deliberate faults and two test calls.

```sh
python3 amaro.py reader --samples
python3 qemu/test_scheduler.py -v
python3 -m qemu.fault_trial
python3 amaro.py check
```

Run `make check-arm32` for the regression suite. Set `INKLAB_TEST_KO=1` to include the optional Linux and KOReader integration. See [runtime verification](native-runtime.md) for the separate LuaJIT parity check.

## Tasks and memory

The [ARM32 startup checks](entry-audit.md#full-reader-startup) validate the memory map and 13 MHz counter before BSS initialization. Interrupt controller wake and the first timer interrupt both have bounded waits. Failures leave a register code for the emulator monitor and stop startup.

[Boot and exception entry](../src/bin/switch32.S) establish LPAE on CPU 0. The [scheduler](../src/bin/scheduler.rs) assigns one ASID and one private stack per ARM user task. All tasks share read-only code. Only the kernel can access its state and the interrupt distributor. The card task exists only in storage builds. The [RAM shelf](ram-map.md) build omits the card task, its interrupt binding, the sector call and the controller mapping. In the standard RAM profile only the reader can access the shelf, with read-only and execute-never permissions. The [USB profile](usb-books.md) grants its import task read-only access to the original shelf for checking existing titles. Startup tests translations at the block boundaries and guard pages.

| Task | Private region, end exclusive | Additional user access |
| --- | --- | --- |
| Reader | 0x40400000–0x40600000 | Frame pool and sector exchange, optional KOReader shared window |
| Checksum | 0x40600000–0x40800000 | Read-only frame pages |
| Panel | 0x41800000–0x41a00000 | Read-only frame pages, 4 MiB scratch, HWTCON and optional MDP registers |
| Input | 0x41a00000–0x41c00000 | UART, EINT, I²C2 and DMA registers, plus I²C1 in the virtual power profile |
| Card | 0x41c00000–0x41e00000 | MSDC registers and the sector exchange page at 0x40fff000 |
| USB, mutually exclusive with Card | 0x41c00000–0x41e00000 | Simulated MTU3 controller, 64 KiB DMA area, original shelf read-only and a separate candidate bank |

The [local-boot USB profile](usb-cable.md) additionally maps the simulator connector page at `0x42011000` read-only in the reader and USB service. Guard pages on either side keep it separate from the USB DMA buffers.

The first page in each driver's private region holds its restartable state. Stacks grow down from the high end. The frame pool begins at 0x40800000. A level-three table excludes the sector page from the panel and checksum mappings. The [DMA buffers](dma.md) have separate Normal non-cacheable CPU mappings. Startup checks the effective translations before running any user service. There is no IOMMU isolation for a misprogrammed DMA engine. These drivers and the optional CPU 1 Linux service remain trusted.

## Scheduling and messages

A trap saves r0–r15 and user status. The kernel runs with IRQs masked and returns through the selected task's saved frame. The ARM32 target uses soft float. This design assumes a single CPU executes the kernel.

When several tasks are ready, a 13 MHz virtual timer limits uninterrupted execution to 2 ms. Drivers have priority 3, the reader 2 and checksum work 1. A ready task gains one point per missed scheduling decision, capped at four. Equal ranks rotate from the previous task. Sleepers and timed device waits use absolute counter deadlines. CPU 0 executes WFI when all tasks are blocked. With no deadline it disarms the timer.

| SVC | Caller and contract |
| --- | --- |
| 0 | Checksum worker returns a 64-bit reply and awaits its next ticket |
| 1, 2 | Reader console output and shutdown |
| 3, 5, 7, 8 | Reader requests input, chip identification, KOReader timed input or idle-aware input. SVC 8 takes the remaining time in r0, from one counter tick to 120 seconds |
| 4, 6 | Reader requests a panel operation or read-only card operation |
| 9, 10 | Driver waits on its assigned interrupt group and acknowledges device status clearance |
| 11 | Driver replies and waits for another request |
| 12, 13 | Reader posts one checksum ticket without blocking or collects the oldest result |
| 14 | Sleep for a relative number of counter ticks |
| 17 | In builds with `bellatrix-power`, the reader requests battery, input, charger and sensor flags (selector 17) or packed voltage and temperature ADC words (18, low and high halves respectively) from the input service |
| 18 | In builds with `bellatrix-usb`, request one library append. The [local-boot build](usb-cable.md) takes the attachment word in r0. The transport tests pass zero. A result of 1 permits mounting the new bank. All other results keep the existing library. |

The optional [virtual battery service](pmic-evidence.md) uses fixed address and register selections. The reader cannot supply a register number, data byte or DMA address. The two calls sample sequentially, so the results can straddle a power change. Unknown selectors and failed calls return `0xffffffff`.

Four FIFO credits include queued, executing and completed work. A fifth post returns false until a reply is collected. The reader keeps submitted frames immutable until collection. Interactive builds post at display submission so checksum work can run while the panel scans. The benchmark defers posting until frame prefetch has finished. Device requests use synchronous register messages. No caller supplies a kernel pointer.

## Failure policy

Ordinary services get two seconds of scheduled time per request at 13 MHz. The optional USB import has a 70-second budget. Its driver retires after one request, including after a fault or timeout. On every exception the scheduler subtracts the elapsed interval, including dispatch overhead. A yield, interrupt or preemption preserves the remaining budget. Time asleep, waiting for a device or waiting for another task to finish is excluded. Device waits have their own deadlines. This watchdog does not enforce an overall wall-clock deadline or cover the reader or kernel.

A service abort, undefined instruction, bad syscall or exhausted budget resets the register frame and clears the driver's private state page. A pure checksum gets a fresh attempt. A failed driver call returns `0xffffffff`. Card reads may be retried once by the caller. A [failed touch probe or transfer](../qemu/touch.md#touch-failure-behavior) leaves the service listening for UART input only. Its DMA buffers are separate from the cleared state page. Touch and display actions are never automatically replayed.

A serial marker such as `!S2/4` means task 2 suffered a data abort. Causes 2, 3, 4, 5 and 6 denote undefined instruction, instruction abort, data abort, protocol failure and watchdog. After three restarts per service the next failure halts the guest. Kernel and reader failures still halt immediately. An interrupted panel transfer with unproven completion [stops the reader](panel-recovery.md) before it can save another position. There is no general recovery for interrupted panel DMA or a failed Linux guest.

The [scheduler test](../qemu/test_scheduler.py) preempts a compute loop, faults the checksum worker, drains multiple FIFO wraps and checks backpressure. Each driver attempts to read kernel memory, restarts and performs real work. After the first page each attempts to read a peer controller. The panel service then spins continuously and the input service yields after each quarter-second burst. Both hit the watchdog. The card service sleeps for 2.25 seconds and replies successfully. The host verifies the failure sequence, a second page and clean shutdown in one boot.

## Terminal faults

QEMU can exit with status zero after a guest failure. On macOS the interactive ARM32 reader [checks shared RAM](../qemu/fault_record.py) before launch and after QEMU returns. A stale, incomplete or unexpected record fails the check. The launcher reports the failed task, cause and restart count. It does not print raw memory. Other platforms skip this check.

The ARM32 linker reserves 64 privileged bytes at `0x402fffc0` in the standard layout. The [relocated reader](high-ram.md) moves the slot to `0x462fffc0` and reports cause 10 for incorrect translation tables before starting the interrupt controller. After validating the handoff, startup clears the first 16 bytes. The terminal handler writes four little-endian words at that address. They hold magic `0x5a464c31`, a payload `0x00GGTTCC` (generation, task, cause) and the complements of the payload and magic. A barrier precedes publication of the magic word. Task 255 means kernel. Cause 7 means UART transmit status stayed busy for 65,536 polls. Cause 8 covers unhandled vectors and failed translation checks. Cause 9 means the [virtual USB shelf import](usb-books.md) failed before the scheduler started. The handler needs no stack, console or storage writes.

The [diskless fault rehearsal](../qemu/fault_trial.py) checks a normal reader and a separate temporary diagnostic build. Both clean controls save page 2. Five more boots inject a reader undefined instruction, an invalid syscall, a kernel undefined instruction, a busy UART and four successive panel service failures. Each must stop on page 1 and surface the expected fault despite a successful QEMU process exit.

The record is volatile. Earlier startup rejections use [register markers](entry-audit.md). A frozen CPU or a single MMIO read that never returns can still prevent publication. There is no guarantee the record survives a physical reset or power loss.

See [standby](power.md), [native reading state](persistence.md) and [the shared Lua chapter counter](native-runtime.md) for the higher-level tests. These results apply to the AO5 simulator. The ARM64 comparison kernel retains its original two-task exchange.
