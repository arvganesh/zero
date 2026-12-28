# Return to stock from Zero

The native ARM32 reader restarted into archived Kindle Linux **from a touch confirmation in Bellatrix4**. The reader requested the reset. The Mac sent the taps and observed the same VM throughout. This feature belongs to a separate simulation build. The regular reader and the Kindle are unchanged.

| Home | Confirmation | Night mode |
| --- | --- | --- |
| ![Home with a Return to stock button](room/zero-return-home.png) | ![Prompt with Cancel and Restart](room/zero-return.png) | ![The same prompt in night mode](room/zero-return-night.png) |

The button opens a prompt and explains that progress in this RAM-only session will be lost. **Restart** requires a new press and release inside the button. Moving more than 48 pixels, leaving the button, touching elsewhere or waking the reader cancels the request. The **Cancel** button restores the same Home screen. A normal `q` at this prompt powers the guest off.

## What ran

The [recorded simulation](guest-return.json) used two instances of the same reader binary. Each started with its own generated 15,758,000,128-byte virtual disk. The Mac checked each disk's complete SHA-256 before launch and after exit.

1. The control opened the prompt and sent `q`. The guest requested PSCI poweroff, then QEMU reported guest shutdown. No reboot occurred.
2. The second run opened the prompt and tapped Cancel. The Home image matched the original pixel for pixel. It then opened a book, turned to page 2, added a bookmark and switched to night mode.
3. The reader returned to Home, opened the prompt again and entered standby. A tap on the Restart location woke the reader. The prompt closed and the night-mode Home image matched the previous one. The reader stayed active.
4. A fresh tap opened the prompt. A separate tap on Restart displayed the restart message. Zero issued one ARM32 PSCI SYSTEM_RESET. The QEMU monitor reported one guest reset and no host reset. The CPU stayed in the running state until the Mac stopped it after the mounts.
5. Archived U-Boot read all 10,658,807 bytes of its boot image. Linux started, identified the ten partitions and mounted the generated user volume and dm-0. The result matched the [independent stock control](stock-geometry.md), including the reservation and waveform warnings. Only p10 received writes in the temporary overlay. Zero generated no observed storage traffic.

## What protects normal exit

The [confirmation sheet](../src/bin/room_return.rs) has its own [gesture check](../src/bin/return_gesture.rs). The last screen has to complete before the reader can issue SVC 19. The [scheduler](../src/bin/scheduler.rs) handles that operation only for the reader task when both argument words match. Normal Quit, display failure and terminal faults retain their existing shutdown paths. The argument pair detects mistakes in the calling convention. It cannot authenticate code.

The `sim-stock-return` profile includes high RAM, the RAM shelf and the Bellatrix display. Its build marker and confirmation message distinguish the image from the ordinary reader in the [ELF checks](../qemu/native_image.py). There is no card service, physical installer or on-disk boot selector. The [simulator's initial handoff](same-vm-reset.md) selects the test reader once. On a reset the model restores its own initial destination, which points to the archived U-Boot. This behavior has not been demonstrated on a PW7.

The [observer](../qemu/guest_return.py) rejects a reset before confirmation, a second reset, a host reset, missing serial output or a changed disk. The [trace check](../qemu/guest_trace.py) independently requires the actual CPU0 PSCI call between the reader and stock accesses. One continuous trace includes 14 display transfers, the handoff and stock storage operations. The observer stops tracing peripheral registers after the guest reset to bound log size. Block I/O tracing continues through the stock boot.

## Reproduce

Run the generated-input tests and verify the saved report from the source directory. The gesture tests require Rust.

```sh
python3 -m unittest -v qemu.test_guest_return qemu.test_guest_trace
python3 tests/test_release_evidence.py -v
```

For the automated virtual touch run, use the [stock simulation prerequisites](stock-geometry.md), the saved AO5 tree and memory inventory, standard ARM32 build tools and at least 3 GiB of free temporary storage. The source archive omits private inputs and vendor images. No physical reader or network connection is needed.

```sh
export ZERO_BELLATRIX_QEMU="$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64"
python3 -m qemu.guest_return --qemu "$ZERO_BELLATRIX_QEMU"
```

Set `ZERO_TEST_GUEST_RETURN=1` with the emulator path to include this run in the unit tests. The [saved evidence checks](../tests/test_release_evidence.py) compare the stock outcome with the independent formatted control.

## Limits

A working reader can request a reboot. A stalled first instruction cannot. The [stalled-start test](same-vm-reset.md) uses a Mac-issued reset. A separate [automatic startup recovery trial](boot-watch.md) adds an independent timer to the simulator. None of these experiments establishes the real watchdog behavior, a physical one-time boot or independent recovery. The archived release is 5.20.3, while the owner reports 5.20.3.0.2. Testing stops after the filesystem mounts, before the stock Home screen. No private backup bytes were added. [Do not flash this build](readiness.md).
