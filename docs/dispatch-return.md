# Starting Zero from one package in virtual RAM

**The ARM32 loader places the reader, hardware tree and books at their final addresses.** The Mac supplies one 20 MiB package and a small loader in a fresh Bellatrix4 virtual machine. The [trial](dispatch-return.json) uses the same Zero reader as the [startup watchdog test](boot-watch.md). It replaces the step where the Mac placed every reader segment and both data files at their final addresses.

**[Keep this build in QEMU](readiness.md).** The Mac still selects the first entry in the paused virtual machine. A modified emulator supplies the independent timer and restores its own reset state. Neither capability has been demonstrated on the physical PW7. A file copied through MTP cannot supply them.

The [timed interruption trial](flight-return.md) follows the same healthy loader through resets while the ARM core copies each payload. It uses no deliberate stop instruction.

## Startup

The [packer](../qemu/dispatch_image.py) checks the reader ELF, sample library, interrupt routes, saved AO5 device tree and Linux resource map before building the package. It checks the entire source, destination and loader windows, including the unused bytes. The saved tree extends 128 bytes past its own reservation. The trial protects the whole 512 KiB slot. The saved map identifies named reservations, while a running Linux kernel may also own unnamed pages.

| Virtual RAM | Contents |
| --- | --- |
| `0x45800000–0x4581ffff` | Loader code, constants, 60 KiB stack and a completion record |
| `0x4c000000–0x4d3fffff` | Source package with a 512-byte header and three payloads |
| `0x46000000–0x462fffff` | Reader image, including gaps and zero-filled data. Entry at `0x46008000` |
| `0x44000000–0x4407ffff` | Device tree slot, 86,144 bytes used |
| `0x48000000–0x48ffffff` | Library slot, 839,680 bytes used |

The [entry code](../qemu/dispatch.S) checks the simulated caller, CPU mode, interrupt mask and memory controls before setting the stack. The [loader](../qemu/dispatch.rs) compares the header against a copy compiled into the loader. It uses fixed addresses and bounded lengths. CRC-32 checks all three sources before any destination write and checks the destinations again before execution. These checks detect accidental damage. They provide no publisher authentication.

The [observer](../qemu/dispatch_return.py) fills all destination payloads with `0xa5` before starting the CPU. Even an omitted zero-fill leaves a visible difference. The observer checks the input and loader bytes, result record, first RAM bank, firmware mappings, unused space and progress area. In the healthy case the running reader has already changed its writable data. The observer therefore checks the immutable part of the kernel and both data files. The separate synthetic test stops at the first instruction and checks the entire image.

## Seven trials

| Input or injected fault | Loader result | Destination bytes copied | Restart |
| --- | ---: | ---: | --- |
| Intact package | 0 | 4,071,552 | Reader confirms return |
| Last byte of header changed | 1 | 0 | Watchdog |
| Kernel entry byte changed | 2 | 0 | Watchdog |
| Final device tree byte changed | 3 | 0 | Watchdog |
| Final library byte changed | 4 | 0 | Watchdog |
| Entry byte changed after copying | 5 | 4,071,552 | Watchdog |
| Stopped halfway through the kernel | 6 | 1,572,864 | Watchdog |

The first five cases share one loader binary. The last two use separately compiled fault fixtures. A forced stop after half a copy tests recovery with incomplete RAM. It does not interrupt a physical flash write.

The healthy reader draws 14 frames, including a bookmarked page, night mode, standby, wake and the return confirmation. For each failure, the observer requires a specific failure record, three observations of the stopped loader instruction, an unanswered startup request, zero frames and one watchdog event. It compares all destination bytes against the expected untouched, partial or damaged contents. A silent console alone cannot pass.

Each VM uses a fresh generated disk and one overlay across its reset. The checks require one guest reset and the archived 5.20.3 Linux [stock control](stock-geometry.md) through init, the ten partitions and the user and dm-0 mounts. The control includes the existing waveform and reservation warnings. The test stops before Kindle Home. The reader and loader must make zero traced accesses to the stock card. Only partition 10 receives stock writes in the overlay. The full base disk must keep its checksum.

## Reproduce offline

The [small ARM test](../qemu/test_dispatch_guest.py) needs a standard `qemu-system-arm` and the Rust `armv7a-none-eabi` target. It tests eight cases at three payload sizes with synthetic bytes and no disks. The additional packer tests need `dtc`. The release evidence check only needs Python.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_dispatch_image qemu.test_dispatch_guest qemu.test_dispatch_return
```

For the seven stock returns, follow the [private simulator setup](boot-watch.md#replay-offline) to set `ZERO_WATCH_QEMU`. Use the local firmware inputs, saved hardware descriptions and at least 3 GiB free after the emulator build. The command takes only an emulator path. It creates temporary test RAM and disks and discards them on exit.

```sh
python3 -m qemu.dispatch_return --qemu "$ZERO_WATCH_QEMU"
```

The source archive includes the loader source, tests and aggregate report. It excludes firmware, private hardware captures, the generated package and binaries built with the device-specific header.
