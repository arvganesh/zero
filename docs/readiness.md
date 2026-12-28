# Zero on the PW7

**Do not flash this build.** The [full baseline rehearsal](zero-readiness.json) booted the native ARM32 reader in QEMU. The simulated card layout would overwrite existing Kindle partitions. Neither a reversible native boot nor independent recovery has been demonstrated on this AO5 running 5.20.3.0.2.

The [foreground watchdog test](inherited-trial.md) kept Zero alive through 35 seconds of simulated standby. A frozen reader and a failed first frame both triggered automatic resets. This tests a QEMU-only profile. The physical timer and recovery path remain unverified.

The [Amaro RAM correction](msdc-trial.md) removes a color-display register that intercepted Linux directory reads. Two of six starts on the original model failed. All six starts on the corrected model reached the early service milestone. The affected emulator must be rebuilt. This change applies only to simulation.

The [extended stock startup test](toprgu-return.md) found a storage risk after the earlier mount checkpoint. Stock Linux issued 2 GiB of unique discard requests on a generated disk with blank p5, p7 and p9. A second boot of that overlay issued none. In a stock-only comparison, a missing version record on p5 triggered a 1 GiB discard of p7. With the matching record in place, all three sampled blocks survived. A separate virtual timer also reset a responsive Zero reader in standby. Neither result establishes the behavior of physical eMMC or the PW7's reset circuit.

The [cover sensor trial](cover.md#ao5-sensor-trial) tested GPIO14 and touch sharing an interrupt in a diskless guest. A separate [standby trial](standby-return.md#key-standby-with-repeated-input) caught four silent power changes despite repeated input. The [wake changes](power.md#input-during-wake) also protect the current page and pending KOReader updates. These runs cover separate simulation builds. Physical suspend, charging under Zero and a reversible native boot remain unverified.

The [new panel tests](panel-power.md) cover the revised ARM32 display checks, KOReader wake behavior and a fresh stock startup test. The [monitored trials](panel-power.md#automatic-return-after-an-unconfirmed-frame) also check that an unconfirmed screen at startup or wake triggers a virtual reset. They also found that stock Linux changed the panel timing during startup. The earlier full rehearsal remains a separate record of its original build.

To check the archived report without connecting a device, run `python3 tests/test_release_evidence.py -v` from the extracted project directory. The [checks](../tests/test_release_evidence.py) compare the reported disk overlap, private backup coverage, synthetic recovery trials and cable evidence. They need only Python. They cannot authenticate a report or establish that a particular binary boots.

The [read-only ARM32 reader](cold-progress.md#read-when-saving-is-unavailable) can open saved progress when the simulated journal fails to sync. The trial rechecked the original bookmark after a session with no attached disk.

The [missing and rejected save trial](save-loss.md) checks how the reader warns about unsaved changes, keeps the last confirmed bookmark intact and returns to stock Linux after sleep.

The [interrupted Linux startup test](remount-return.md) retains the same virtual disk across two restarts. Resetting just after the user mount triggered filesystem recovery on the next boot. Resetting later did not. The sample data block matched across both cases.

The [retained boot pair](restore-check.md#check-one-boot-pair) matched four archived components. No complete user-area capture was supplied. The [offline rebuild tool](user-area.md#rebuild-a-local-copy) checks copies without giving them independent backup credit.

The [three-area readback test](restore-check.md) caught reversed boot images and a stale sector inside a file on a clean ext4 filesystem. It used generated data throughout.

The [compact backup rehearsal](compact-backup.md) checked a partial export in RAM. Hardware coverage remains zero for the ten numbered partitions.

In the [automatic startup recovery rehearsal](boot-watch.md), a simulated timer restarted stock Linux in five failed starts. Two successful starts also returned to Linux on request. This mechanism exists only in a separate emulator build. It gives no assurance that an actual PW7 can recover.

The [runtime watchdog trial](live-watch.md) checks whether the reader's input loop keeps running after Home. It includes a quiet page, automatic standby, wake and three injected freezes. Ordinary sleep and physical power use still need separate verification.

The [progress recovery trial](save-return.md) adds a separate simulator journal to that reader. It tests the last confirmed page and bookmark after a freeze, a partially written sector and stock startup. It leaves the physical storage question open.

The [power and recovery trial](power-return.md) checks 20 simulated cover cycles, six power states and the same interrupted save. No charging current, battery percentage or physical suspend behavior was measured.

The [closed-cover trial](standby-return.md) changes the simulated power supply while the cover stays shut. It checks a missed unplug notification and verifies the restored screen after an interrupted save.

The [ARM loader trial](dispatch-return.md) checks the package and copies the reader, tree and library inside the simulated board. It also tests a failed readback and an interrupted copy. The Mac still selects the loader once in virtual RAM.

The [timed interruption trial](flight-return.md) resets the simulated board during each of the three copies. Its timer is part of the emulator. The initial state and ownership of the physical watchdog remain unknown.

The [boot area comparison](capacity-return.md) checks both 4 MiB sizes against the saved PW7 metadata, the emulator configuration and the boot log. Matching the sizes leaves the physical startup and restore paths unverified.

The [compressed backup trial](packed-return.md) exercises the complete synthetic user area with only one raw split file staged at a time. The Mac rebuilds the image. It still needs independent access to a failed device for any physical recovery.

## Reproduce the rehearsal

From the project directory with the [AO5 emulator](../qemu/README.md), both Rust targets, `e2fsprogs` and previously saved hardware tree available locally, run the following command.

```sh
python3 -m qemu.readiness
```

The command reads saved diagnostics, builds the native reader without the KOReader service, audits the ELF and starts QEMU with temporary card files. The three samples are bundled. The private device tree and memory inventory stay outside the source archive. A missing or mismatched tree skips the Zero guest trials. The optional stock and backup checks below can run independently. Missing memory evidence reports as unavailable. The report goes to stdout. Exit code 2 means installation is withheld, including when the simulation passes. Exit code 1 signals a tool or rehearsal error. There is no device writer.

The test checks Home, reading, standby, resume and clean shutdown in order. It then damages a disposable boot header and separately starts a virtual CPU in the stopped state. After each expected failure the **Mac** restarts QEMU on the original working snapshot. The physical bootloader, watchdog and recovery behavior remain unknown. The reader's [Retry screen](reading-room.md) handles card failures after startup only.

The separate [diskless trial](ram-map.md) runs a native ARM32 build with no card service or disk attachment. The last run opened a 102-record sample shelf, entered standby, resumed and exited. The trace recorded zero modeled MMC operations. A separate run of the card ROM reading a bad header produced MMC operations, confirming the trace could detect them. The Mac creates the guest and supplies its memory. Physical one-time boot remains unverified.

The [relocated diskless reader](high-ram.md) moves the complete reader and its working memory 96 MiB higher in a separate build. The `high_ram` trial compares the first 48 MiB before and after loading, across seven screens and after exit. It checks eleven conflicting reservations and twenty-one incorrect translation tables. It requires both the saved tree and Linux memory inventory.

The [native progress journal](journal.md) recovered page 2 and one bookmark across an interrupted write. The same reader image started three times with zero traced MMC events. Its two slots live on the Mac. The separate four-boot `journal_commit` trial verifies the interactive save path. A queued cover close waits for the save, storage failure or a missing reply disables saving while reading continues, and a new session can save and recover page 3 with a bookmark. Physical durability and kernel recovery remain independent requirements.

The [shelf change test](shelf-change.md) moves an edition with its bookmark into a new profile, verifies the new book starts clean and reopens both libraries. It leaves the original profile unchanged.

The [journal capacity trial](journal.md#full-storage-and-interrupted-saves) ran ten ARM32 launches. A quota error, two interrupted first saves and failed syncs exercised recovery on the Mac. The physical storage path remains untested.

The [DMA checks](dma.md) verify the CPU mappings before starting the drivers. A separate diagnostic build must reject ten corrupted mappings before any peripheral access beyond the interrupt controller. The report records these results under `diskless.dma`. The [translated display trial](iova.md) compares ten screens and checks saved progress on both address mismatches. See `translated_display`. The physical IOMMU remains untested.

The [display check](display-map.md) resolves the controller's memory, DMA, clock, power and interrupt providers in the saved tree. The [refresh failure trials](panel-recovery.md) run the same ARM32 reader through six cases and compare the confirmed screens with saved progress. Physical panel power, waveforms and DMA translation remain unverified.

## Entry, restart and input checks

The [isolated diagnostic](entry-audit.md) produced no modeled MMIO in twelve runs covering success, input rejection, an undefined instruction and a stall. The tracing control recorded one UART read. This is a different binary from the reader.

A [returning ARM32 diagnostic](return-trial.md) now checks two simulated locations outside the named stock kernel ranges. In each VM a synthetic caller can resume after a rejected argument and an injected exception. It starts the same diskless reader only after a clean repeat check. The trial covers neither return from the full reader nor a physical stock recovery path.

The [full reader startup check](entry-audit.md#full-reader-startup) uses the same ELF as the successful diskless trial. Six CPU configurations, seven tree header or memory errors, nine changes to interrupt, CPU or shutdown descriptions and eight display DMA routing errors must each produce the expected rejection code, leave the writable image unchanged and trigger no modeled MMIO. The saved controller route appears in `hardware.interrupt_route`. Tree parsing still uses stack RAM. The result is recorded under `diskless.handoff`.

The [touch routing and fault checks](../qemu/touch.md#hardware-evidence-and-wake) distinguish the three sensor candidates in the tree from the chip identified in the Linux log. The diskless reader exercises nine cases covering normal navigation, controller errors, failed identification, damaged reports and standby. Compare `hardware.touch_route` and `diskless.touch` in the report. The UART fallback only helps on systems with an available console.

On macOS the [terminal fault rehearsal](kernel.md#terminal-faults) verifies that the launcher detects guest failures even when QEMU exits with status zero. The `terminal_faults` section records two clean controls and five failures, including a panel service that exhausts its three restarts. The build with injected faults is temporary and has a separate digest. This check uses volatile simulator RAM and is skipped on other hosts.

The [one-attempt boot trial](boot-once.md) checks an independent virtual timer and a single-use boot request. Three cases must each reset once and resume the diskless reader, including a reset on page two. Four controls require no reset. See `boot_once` and the separate [stock watchdog measurements](watchdog-map.md) under `watchdog_evidence`. No simulated result identifies a physical return path.

The [retained RAM recovery test](slot-restore.md) runs the relocated reader with no QEMU image loaders. The simulated ROM checks two independent image copies and verifies the active copy on each boot. Four interrupted attempts must select the fallback after exactly one watchdog reset. Four damaged-input or readback cases must stop in the ROM. See `slot_restore` for all twelve cases. The fallback is another Zero image in simulated RAM.

The [warm-reset progress test](retained-progress.md) interrupts the first save, freezes after a bookmark and interrupts the following page turn. See `retained_progress` for the exact recovered generations and display checks. This requires RAM to survive the reset.

The [cold restart test](cold-progress.md) discards the guest RAM between six launches. The dedicated simulation build writes only to a private journal file. Three forced exits, a refused write, two partial writes and a subsequent repair must preserve the last complete record. See `cold_progress` for counters, display checks and 28 mapping rejections. The physical Kindle storage interface remains unverified.

The [front light trial](front-light.md) checks 27 screens over two cold boots. See `front_light` for the simulated behavior and `front_light_map` for [evidence from the saved AO5 tree and log](front-light-hardware.md). Physical brightness and sleep current remain unknown.

The [user-store test](user-store.md) runs 19 cases with a generated ext4 card and a separate resident reader. See `user_mount` for evidence from the saved logs and `user_store` for the simulated file boot. Recovery after an interrupted copy depends on retained virtual RAM.

The [archived firmware layout](user-store.md#why-an-mtp-upload-is-insufficient) changes the file boot plan. The shared directory maps below the filesystem root. The loader rejects the archived format before directory lookup. A separate [offline header check](user-area.md#inspect-the-user-store) can compare existing local evidence with the model. The installed filesystem features and the device's ability to start Zero remain unverified.

The [reset rehearsal](watchdog.md) restarted the same virtual machine after a stalled guest. It observed a fresh CPU state and a new boot generation. Persistent failure stopped at two resets. This tests a Mac supervisor with a synthetic clock. Watchdog ownership and recovery on a real Kindle remain unresolved.

The optional [two-emulator comparison](cross-display.md) tests the diskless reader with both default and v2 FocalTech contact reports. The same option runs a separate [virtual battery trial](pmic-evidence.md) with a [fixed temperature sample](thermal.md) through three [simulated cover](cover.md) cycles. The power build independently rejects twelve inconsistent power routes before peripheral access. See `pmic_trial.admission`. The [USB trials](usb-books.md) cover recovery without rebooting, live import into a running library and a stalled USB service after the final acknowledgement. See `usb_books`, `usb_live` and `usb_fault`. The [local USB boot test](usb-cable.md) also checks power-only mode, user consent, interruption and power changes with a closed cover across five fresh boots. The same reader rejects 22 altered I²C0 routes before peripheral access. Bus traces check for unintended writes and reads of the detector interrupt latches. The simulated detector confirms SDP only. The captured Kindle connections used CDP. See `connector_map` for the [static detector check](connector-hardware.md) and `cable_trial` for simulated behavior. The saved report includes all six Bellatrix tests. Without `--bellatrix-qemu`, these tests are marked as unrun. The static USB resource check uses only the saved device tree.

```sh
python3 -m qemu.readiness --bellatrix-qemu /path/to/bellatrix4/qemu-system-aarch64
```

The [PW7 storage trial](user-area.md) compares guest and host GPT validation, verifies the exact read set and checks early rejection in the normal reader and reset ROM. It uses a generated disk. To check a separate private backup, supply `--user-backup` with its local bundle directory. User-area coverage and the two boot-area checks are reported independently.

## Rehearse stock startup and backup reconstruction

The [stock geometry test](stock-geometry.md) boots archived 5.20.3 twice on fresh disks using the measured PW7 partition extents. It requires five local firmware inputs and Bellatrix4. The [reassembly trial](user-area.md#rehearse-backup-reassembly) recreates a full synthetic image from each supported backup format. Each option is independent and opt-in. The saved report includes both under `stock_geometry` and `reassembly`.

```sh
python3 -m qemu.readiness --bellatrix-qemu "$(cat target/ao5-lab/build-dir)/build/qemu-system-aarch64" --stock-geometry --stock-return --reassembly
```

The archived Linux kernel discovered all ten partitions. It mounted the generated user store and wrote to p10 in its disposable overlay. With p10 blank, the user-store mount failed even though the system reached the dm-0 mount. The [separate readback checker](user-area.md#compare-an-independent-readback) can compare two existing local backup bundles without launching an OS. These results leave physical recovery and one-time boot unverified.

The [cold restart trial](stock-return.md) attaches a fresh PW7-size disk to the relocated reader and starts stock in a new VM after each of three stops. The Mac selects the next boot. See `stock_return` in the report for each pair and the separate storage controls.

The [same-VM reset trial](same-vm-reset.md) retains the virtual disk overlay and RAM backing file between Zero and stock. Its [separate report](same-vm-reset.json) records host-requested resets only.

The [reader-initiated restart](guest-return.md) uses a separate opt-in ARM32 build. A confirmed tap caused one guest reset and stock Linux mounted both filesystems without a host reset. This route needs a responsive reader. See the [recorded result](guest-return.json).

The separate [kernel loss and repair test](stock-return.md#kernel-loss-and-repair) records [its own result](stock-repair.json). The Mac reconstructed a generated disk after p1 loss. The complete disk digest matched before archived Linux started. This needs access to the disk from outside the failed system.

## What the rehearsal found

| Area | Result |
| --- | --- |
| Storage | The original FAT32 demo volume overlaps partitions 1 through 8 of the [ten-partition inventory](../qemu/ao5-emmc.csv). The 4 MiB virtual boot container falls entirely inside partition 8. The full virtual disk spans all ten partitions, including user data, and exceeds the physical user area by 1,421,869,056 bytes. Stock uses Falcon storage. Even Zero's simulated read path resets a controller. |
| Backups | The [offline integrity check](../qemu/recovery.md#local-backup-check) verified two 4 MiB eMMC boot areas. They cover zero bytes of the numbered partitions, including the 13 MiB kernel partition. The [destination space check](user-area.md#check-available-space) estimates whether a complete 15,758,000,128-byte user-area backup and its receipts would fit on a chosen volume. |
| RAM | The original loaded segments and scratch buffers overlap the captured Linux kernel. The high RAM build avoids those named ranges in simulation. The captured tree also has 128 bytes outside its recorded reservation. A different startup environment needs its own confirmed memory ownership. |
| Boot and recovery | The installed kernel lacks standard kexec support. A backup cannot restore itself if the device fails before USB services start. Require a demonstrated independent stock restore and a reversible native boot before persistent changes. |
| Peripherals | Nine areas are tracked in the report. Matching device-tree nodes identifies the hardware. The display power sequence, DMA, touch, watchdog, fuel gauge, thermal and sleep behavior still need independent validation. |
| Connectivity | The saved tree includes MediaTek MTU3 and Wi-Fi nodes. The [Mac inbox](exchange.md) uses local files and the [TCP probe](../net/README.md) uses memory. The [virtual USB reader](usb-books.md) imports a library into RAM. [Physical USB](usb-device.md), radio firmware and Wi-Fi association still need device integration. |

For the underlying evidence see [recovery](../qemu/recovery.md), [entry state](../qemu/native-entry.md), [peripherals](../qemu/native-peripherals.md) and [stock power observations](pw7-power.md).

## What to build next

| Priority | Feature | How to tell it works |
| --- | --- | --- |
| Before installation | Independent recovery and one-time boot | A failed test kernel can be abandoned and the original system restored even when Linux cannot start. Rehearse this independently of the normal reader. A saved disk copy alone cannot demonstrate this. |
| Before daily use | Durable reading state | Interrupt a save at every step. On restart, recover the last complete position, notes and highlights without losing the previous copy. Repeat the Mac full-storage tests on the target and check duplicate imports. The new guest-managed journal requires a QEMU device. Its Mac backing file survives process exit. Native Kindle storage and real power interruption remain untested. |
| Before daily use | Sleep and charging | Check real suspend current, charging temperature limits and wake sources. A cover, power key or cable event should produce one predictable transition. The first wake gesture must leave the page unchanged. |
| Before daily use | E Ink and front light | Verify a full refresh clears accumulated ghosting. Confirm both physical channels follow the [simulated preferences](front-light.md). Measure current during sleep and check that waking restores both levels. |
| File transfer | Charge only or transfer books | The [virtual reader](usb-cable.md) starts with data off and requires a tap to import. Verify the physical connector, durable book inbox and exported notes. Interrupt a copy, reconnect and verify no incomplete book appears. Keep OS partitions and live profile files private. |
| Optional networking | Browse a local OPDS catalog | Add a radio driver and connection status before exposing a Wi-Fi toggle. Download a book into the same inbox, validate it before publishing and test disconnection mid-transfer. Keep reading available offline. |
