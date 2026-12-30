"""Deterministic local preview of a future source distribution. Never publishes."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import os
import re

os.chdir(Path(__file__).resolve().parent)
names = """
.cargo/config.toml .gitignore Cargo.lock Cargo.toml kernel.ld README.md HANDOFF.md Makefile
CONTRIBUTING.md DEV_PLAN.md SECURITY.md THIRD_PARTY.md Zero.html Zero-Simulator.html
Zero-Paperwhite.html stock_trial.py stock/reader.html stock/render.cjs stock/identify.html
reader/Cargo.toml reader/src/main.rs tests/identify.mjs tests/test_reader_snapshot.py
benchmarks/pre-reader/Cargo.lock benchmarks/pre-reader/Cargo.toml benchmarks/pre-reader/src/packed.rs
tests/stock.cjs tests/test_stock_trial.py docs/stock-browser.md
web/device.js web/device.html web/device.css web/library.js web/panel.js web/plates.js
plates.py samples/Zero-Display-Test.pdf docs/panel-test.md tests/test_plates.py
tests/simulator.cjs tests/panel.cjs tests/test_architecture.py
uni/Cargo.toml uni/Cargo.lock uni/build.rs uni/.gitignore uni/kernel.ld uni/src/boot.S uni/src/main.rs
compare_arch.py docs/architecture.md
benchmarks/architecture/run.json benchmarks/architecture/comparison.svg benchmarks/architecture/paired.csv
benchmarks/architecture/cases.csv benchmarks/architecture/probes.csv
panel/src/lib.rs panel/src/touch.rs panel/tests/inklab.rs panel/Cargo.toml panel/Cargo.lock
panel/probe/.gitignore panel/probe/Cargo.toml panel/probe/Cargo.lock
panel/probe/src/main.rs panel/probe/probe.ld panel/probe/run.py
compare_panels.py tests/test_compare_panels.py docs/generations.md
compare_releases.py tests/test_compare_releases.py docs/paperwhite-review.md
benchmarks/hardware/pw-release-diff.json
usb_status.py tests/test_usb_status.py tests/test_release_evidence.py docs/PW7-MTP-for-DeepSeek.md
stock/mtp_pull.c tests/mtp_device.c tests/test_mtp_pull.py
benchmarks/hardware/panel-diff.json benchmarks/hardware/qemu-panel.txt
build.py package_source.py report.py run.py transfer.py
docs/transfer.md docs/engines.md docs/hardware.md docs/measurements.md
qemu/watchdog_map.py qemu/test_watchdog_map.py docs/watchdog-map.md
qemu/boot_once.rs qemu/boot_once_rom.rs qemu/boot_once_trial.py qemu/test_boot_once.py docs/boot-once.md
qemu/entry_audit.py docs/entry-audit.md qemu/watchdog.py qemu/test_watchdog.py docs/watchdog.md
qemu/return_probe.rs qemu/return_probe.ld qemu/return_map.py qemu/return_elf.py qemu/return_trial.py
qemu/test_return_map.py qemu/test_return_elf.py qemu/test_return_trial.py docs/return-trial.md
src/display_completion.rs qemu/display_map.py qemu/test_display_map.py docs/display-map.md
qemu/panel_power_map.py qemu/test_panel_power_map.py qemu/panel_power.py qemu/test_panel_power.py
qemu/panel_watch.py qemu/test_panel_watch.py docs/panel-watch.json
qemu/panel_journal.py qemu/test_panel_journal.py docs/panel-journal.json
qemu/wrot_trial.py qemu/test_wrot_trial.py docs/panel-power.md docs/panel-power.json docs/panel-return.json
qemu/panel_trial.py qemu/test_panel_trial.py qemu/test_ko_panel.py docs/panel-recovery.md
qemu/touch_map.py qemu/test_touch_map.py qemu/touch_trial.py qemu/test_touch_trial.py
src/touch_report.rs qemu/cross_display.py qemu/test_cross_display.py docs/cross-display.md
qemu/entry_probe.rs qemu/entry_probe.ld qemu/test_entry.py qemu/compare_bellatrix.py src/bin/entry_guard.S src/bin/entry_check.rs src/bin/ao5_memory.rs src/bin/ao5_irq.rs
qemu/irq_map.py qemu/irq_trial.py qemu/test_irq_map.py qemu/test_irq_trial.py
qemu/test_startup_wait.py qemu/handoff_trial.py qemu/test_handoff_trial.py
qemu/native-entry.md qemu/native-peripherals.md qemu/recovery.md
src/bin/ram_shelf.rs qemu/ram_shelf.py qemu/ram_map.py docs/ram-map.md
qemu/test_ram_shelf.py qemu/test_ram_map.py qemu/test_ram_guest.py
src/bin/high_map.rs qemu/high_trial.py qemu/high_isolation.py docs/high-ram.md
qemu/test_high_map.py qemu/test_high_trial.py qemu/test_high_isolation.py
qemu/slot_map.py qemu/slot_watch.py qemu/slot_trial.py qemu/slot_rom.rs qemu/slot_logic.rs qemu/slot_entry.S
qemu/user_rom.rs qemu/user_replay.rs qemu/user_ext4.rs qemu/user_ext4_tests.rs qemu/user_trial.py qemu/user_fixture.py
qemu/test_user_fixture.py qemu/test_user_trial.py docs/user-store.md
stock/arm32/user_mount.py stock/arm32/test_user_mount.py
qemu/test_slot_map.py qemu/test_slot_watch.py qemu/test_slot_trial.py docs/slot-restore.md
qemu/retained.py qemu/retained_trial.py qemu/test_retained.py qemu/test_retained_guest.py qemu/test_retained_trial.py docs/retained-progress.md
src/bin/room_nvm.rs qemu/cold_store.py qemu/cold_reader.py qemu/cold_trial.py docs/cold-progress.md
qemu/frozen_shelf.py qemu/test_frozen_shelf.py qemu/snapshot_trial.py docs/read-only.json
qemu/change_shelf.py qemu/test_change_shelf.py qemu/shelf_trial.py docs/shelf-change.json docs/shelf-change.md
qemu/test_cold_store.py qemu/test_journal_device.py qemu/test_nvm_guest.py qemu/test_cold_trial.py
docs/low-battery.md qemu/test_low_battery.py qemu/battery.py qemu/test_battery.py qemu/readiness.py qemu/test_readiness.py docs/readiness.md docs/zero-readiness.json
qemu/native_image.py qemu/test_native_image.py qemu/readiness_hw.py qemu/test_readiness_hw.py
qemu/exchange.py qemu/test_exchange.py docs/exchange.md qemu/catalog.py qemu/test_catalog.py
net/.gitignore net/Cargo.toml net/Cargo.lock net/src/lib.rs net/README.md net/examples/catalog.rs
net/src/ethernet.rs net/src/bluetooth.rs net/examples/bluetooth.rs
qemu/radio_map.py qemu/test_radio_map.py docs/radios.md docs/updates.md docs/recovery.md
stock/arm32/build.py stock/arm32/main.rs stock/arm32/Cargo.toml stock/arm32/Cargo.lock
stock/arm32/check.sh stock/arm32/report.py stock/arm32/test_report.py
stock/arm32/private_file.py stock/arm32/test_private_file.py stock/arm32/gpt.py stock/arm32/test_gpt.py
stock/arm32/kernel_profile.py stock/arm32/test_kernel_profile.py
stock/arm32/user_superblock.py stock/arm32/test_user_superblock.py
stock/arm32/ext_samples.py stock/arm32/test_ext_samples.py
stock/arm32/critical_content.py stock/arm32/test_critical_content.py
stock/arm32/user_area.py stock/arm32/test_user_area.py src/ao5_gpt.rs docs/user-area.md
qemu/storage_fixture.py qemu/storage_trial.py qemu/test_storage_trial.py
qemu/stock_geometry.py qemu/test_stock_geometry.py docs/stock-geometry.md
qemu/stock_return.py qemu/test_stock_return.py qemu/idle_card.py qemu/test_idle_card.py
qemu/stock_repair.py qemu/test_stock_repair.py docs/stock-repair.json
qemu/warm_return.py qemu/test_warm_return.py qemu/warm_trace.py qemu/test_warm_trace.py
docs/same-vm-reset.md docs/same-vm-reset.json
src/bin/return_gesture.rs src/bin/room_return.rs
qemu/guest_return.py qemu/guest_trace.py qemu/test_guest_return.py qemu/test_guest_trace.py
qemu/recovery_stage.py qemu/test_recovery_stage.py
qemu/remount_return.py qemu/remount_trace.py qemu/test_remount_return.py qemu/test_remount_trace.py
docs/remount-return.md docs/remount-return.json
src/bin/boot_ack.rs qemu/build_watch.py qemu/zero-watch.inc
qemu/watch_return.py qemu/test_watch_return.py qemu/watch_trace.py qemu/test_watch_trace.py
qemu/live_return.py qemu/test_live_return.py qemu/live_mailbox.py qemu/test_live_mailbox.py
docs/live-watch.md docs/live-watch.json docs/live-mailbox.json
qemu/build_save.py qemu/zero-journal.inc qemu/save_return.py qemu/test_save_return.py
qemu/save_trace.py qemu/test_save_trace.py docs/save-return.md docs/save-return.json
qemu/save_loss.py qemu/test_save_loss.py qemu/test_loss_trace.py docs/save-loss.md docs/save-loss.json
qemu/build_power.py qemu/zero-power.inc qemu/power_return.py qemu/test_power_return.py
qemu/power_trace.py qemu/test_power_trace.py docs/power-return.md docs/power-return.json
src/lid.rs src/bin/ao5_lid.rs qemu/lid_map.py qemu/test_lid_map.py docs/lid-map.json
qemu/lid_trial.py qemu/test_lid_trial.py docs/lid-trial.json qemu/test_ko_exit.py
qemu/open_standby.py qemu/test_open_standby.py docs/open-standby.json
qemu/standby_return.py qemu/test_standby_return.py docs/standby-return.md docs/standby-return.json
docs/room/power-unplugged.png docs/room/power-connected.png docs/room/power-charging.png
docs/room/save-disabled.png docs/room/unsaved-restart.png
docs/room/power-full.png docs/room/power-alert.png docs/room/power-sensor.png
qemu/watch_mailbox.py docs/boot-watch.md docs/boot-watch.json docs/watch-mailbox.json
qemu/dispatch.rs qemu/dispatch.ld qemu/dispatch.S qemu/dispatch_image.py qemu/dispatch_return.py
qemu/test_dispatch_image.py qemu/test_dispatch_guest.py qemu/test_dispatch_return.py
docs/dispatch-return.md docs/dispatch-return.json
qemu/flight_copy.py qemu/test_flight_copy.py qemu/flight_return.py qemu/test_flight_return.py
docs/flight-return.md docs/flight-return.json
qemu/build_toprgu.py qemu/zero-toprgu.inc qemu/toprgu_return.py qemu/toprgu_trace.py qemu/test_toprgu_return.py
qemu/build_msdc.py qemu/zero-msdc.inc qemu/msdc_trace.py qemu/msdc_trial.py qemu/test_msdc_trial.py
docs/msdc-trial.md docs/msdc-trial.json
src/bin/inherited.rs qemu/inherited_trial.py qemu/inherited_check.py qemu/test_inherited_trial.py
docs/inherited-trial.md docs/inherited-trial.json
qemu/pdata_trial.py qemu/test_pdata_trial.py docs/toprgu-return.md docs/toprgu-return.json docs/pdata-trial.json
qemu/build_capacity.py qemu/capacity_return.py qemu/test_capacity_return.py
stock/arm32/boot_capacity.py stock/arm32/test_boot_capacity.py
docs/capacity-return.md docs/capacity-return.json
stock/arm32/pack_split.py stock/arm32/test_pack_split.py
stock/arm32/boot_profile.py stock/arm32/test_boot_profile.py
stock/arm32/reassemble.py stock/arm32/test_reassemble.py
stock/arm32/gzip_piece.py stock/arm32/test_gzip_piece.py
stock/arm32/receipt_check.py stock/arm32/test_receipt_check.py
qemu/packed_return.py qemu/test_packed_return.py docs/packed-return.md docs/packed-return.json
docs/guest-return.md docs/guest-return.json docs/room/zero-return-home.png
docs/room/zero-return.png docs/room/zero-return-night.png
qemu/test_high_mdp_guest.py docs/stock-return.md
qemu/reassembly_trial.py qemu/test_reassembly_trial.py
stock/arm32/restore_check.py stock/arm32/test_restore_check.py
qemu/restore_trial.py qemu/test_restore_trial.py docs/restore-check.md docs/restore-check.json
stock/arm32/compare_backup.py stock/arm32/test_compare_backup.py stock/arm32/amaro_reference.py
stock/arm32/compact.py stock/arm32/compact.sh stock/arm32/test_compact.py stock/arm32/test_compact_compare.py
qemu/compact_trial.py qemu/test_compact_trial.py docs/compact-backup.md docs/compact-trial.json
stock/arm32/layout.py stock/arm32/test_layout.py stock/arm32/backup_audit.py stock/arm32/test_backup_audit.py
qemu/ao5-emmc.csv stock/arm32/README.md
docs/room/zero-controls.png docs/room/zero-layout.png docs/room/zero-focus.png docs/room/zero-full.png docs/room/zero-results.png docs/room/zero-night.png docs/room/ko-home.png docs/room/ko-other-home.png docs/room/ko-library.png docs/room/ko-page3.png docs/room/ko-menu.png docs/room/reading.png docs/room/type.png
docs/kernel.md src/bin/scheduler.rs qemu/test_scheduler.py
qemu/fault_record.py qemu/test_fault_record.py qemu/fault_trial.py qemu/test_fault_trial.py
src/panel_dma.rs src/bin/ao5_dma.rs qemu/test_ao5_dma.py qemu/iova_trial.py qemu/test_iova_trial.py docs/iova.md
qemu/dma_trial.py qemu/test_dma_trial.py qemu/test_pmic_ownership.py qemu/pmic_ownership.rs docs/dma.md
docs/pw7-power.md docs/room/zero-charging.png stock/arm32/power_evidence.py stock/arm32/test_power_evidence.py
docs/pw7-readings.csv stock/arm32/measure.py stock/arm32/quick.sh
docs/room/zero-search.png docs/room/library-membership.png docs/room/stats-hold.png docs/room/stats-restored.png
docs/front-light.md docs/front-light-hardware.md docs/room/zero-front-light.png src/bin/room_light.rs
qemu/frontlight.py qemu/light_map.py qemu/light_profile.py qemu/light_trial.py
qemu/test_frontlight.py qemu/test_light_map.py qemu/test_light_profile.py qemu/test_light_model.py
docs/power.md src/bin/power.rs qemu/test_power.py docs/cover.md qemu/test_cover.py
src/bin/pmic.rs src/pmic_status.rs qemu/pmic_map.py qemu/test_pmic_map.py docs/pmic-evidence.md docs/thermal.md
qemu/pmic_admission.py qemu/pmic_trial.py qemu/test_pmic_trial.py docs/room/zero-virtual-battery.png
src/pmic_current.rs docs/current.md src/bin/detector.rs src/bin/ao5_connector.rs
qemu/detector_ownership.rs qemu/test_detector_ownership.py
qemu/detector_trace.py qemu/test_detector_trace.py qemu/connector_admission.py qemu/test_connector_admission.py
src/connector.rs src/bin/cable.rs qemu/cable_trial.py qemu/test_cable_trial.py qemu/test_cable_view.py
qemu/connector_map.py qemu/test_connector_map.py docs/connector-hardware.md docs/usb-cable.md
src/bin/usb_ecm.rs src/bin/usb_shelf.rs src/usb_books.rs qemu/usb_map.py qemu/test_usb_map.py
src/shelf_check.rs qemu/usb_live.py qemu/test_usb_live.py qemu/usb_view.py qemu/usb_window.m
qemu/usb_fault.py qemu/test_usb_fault.py docs/room/zero-import.png docs/room/zero-imported.png
qemu/usb_books.py qemu/test_usb_books.py docs/usb-device.md docs/usb-books.md docs/room/zero-usb-book.png
src/journal.rs src/bin/room_journal.rs qemu/journal.py qemu/journal_trial.py
qemu/test_journal.py qemu/test_journal_boot.py qemu/commit_trial.py qemu/test_commit_trial.py docs/journal.md
qemu/space_trial.py docs/space-recovery.json
docs/persistence.md qemu/persistence.py qemu/notebook.py qemu/test_persistence.py src/bin/room_state.rs
docs/native-runtime.md src/bin/room_runtime.rs runtime/chapter.lua runtime/chapter.rs runtime/compile.py runtime/test.rs
docs/reading-room.md src/bin/room.rs src/bin/room_ink.rs src/bin/room_library.rs src/bin/room_ko.rs
Zero-Reader.command Zero-USB.command qemu/pick_books.m qemu/room_cover.c qemu/room.py qemu/room_font.c qemu/test_room.py qemu/test_focus.py qemu/ko/debian.json qemu/ko/init qemu/ko/inklab.lua qemu/ko/zero.lua qemu/ko/focus.lua
src/bin/room_organize.rs src/bin/room_insights.rs qemu/insights.py qemu/test_insights.py qemu/test_organize.py
qemu/ko/accelerate.py qemu/ko/theme.lua qemu/ko/linux.dts qemu/ko/mail.c qemu/ko/service.py qemu/ko/start.S
qemu/boot_fit.py qemu/reset.rs qemu/reset.ld qemu/test_boot.py qemu/boot.md
src/bin/fdt.rs src/bin/msdc_pio.rs
qemu/hw/sd/amaro-msdc.c qemu/book_image.py qemu/storage.md src/bin/book.rs src/bin/msdc.rs
qemu/hw/input/amaro-touch.c src/bin/touch.rs src/bin/irq32.rs qemu/touch.md
qemu/hw/display/amaro-hwtcon.c src/bin/hwtcon.rs qemu/hwtcon.md
qemu/test_arm32.py qemu/test_native_faults.py qemu/entry32.rs qemu/entry32.ld src/bin/ao5_fdt.rs src/bin/ao5_power.rs src/bin/switch32.S
benchmarks/pre-epd/.cargo/config.toml
amaro.py qemu/ao5_map.py qemu/ao5-stock.csv qemu/ao5-live.csv qemu/ao5-hardware.md qemu/README.md qemu/inspect_ao5.py qemu/integration.patch qemu/hw/arm/amaro.c
qemu/hw/display/inklab-epd.c qemu/include/hw/display/inklab-epd.h qemu/tests/qtest/inklab-epd-test.c
benchmarks/pre-epd/README.md benchmarks/pre-epd/compare_arch.py benchmarks/pre-epd/kernel.ld benchmarks/pre-epd/run.py
benchmarks/pre-epd/src/bench.rs benchmarks/pre-epd/src/bin/linux.rs benchmarks/pre-epd/src/bin/micro.rs
benchmarks/pre-epd/src/bin/switch.S benchmarks/pre-epd/src/lib.rs
src/epd.rs src/bench.rs src/cache.rs src/packed.rs src/lib.rs src/wasm.rs
src/bin/linux.rs src/bin/micro.rs src/bin/mailbox.rs src/bin/preview.rs src/bin/switch.S
samples/The-Night-Train.txt samples/The-Night-Train.epub samples/Windfall.txt samples/Windfall.epub
sample.py samples/The-Crossing.txt samples/The-Crossing.epub
tests/browser.mjs tests/fixture.py tests/test_benchmark.py tests/test_transfer.py
web/art.js web/book.js web/charts.js web/common.js web/extras.js web/import.js
web/index.html web/reader.js web/style.css benchmarks/qemu-baseline.txt
""".split()

for guest in ('micro','uni'):
    for i in range(1,7):
        names.append(f'benchmarks/architecture/{guest}-{i}.txt')

for phase in ("first","current","verified","transport"):
    folder=Path("benchmarks")/phase
    for file in folder.iterdir():
        if re.fullmatch(r"(?:(?:linux|micro|futex)-[1-6]\.txt|(?:probes|cases)\.csv|summary\.json|comparison\.svg)",file.name):
            names.append(str(file))

archive=Path("Zero-source.zip")
with ZipFile(archive,"w") as z:
    for name in sorted(names):
        p=Path(name)
        if not p.is_file() or p.is_symlink() or p.resolve()!=Path.cwd()/p:
            raise RuntimeError(f"Unexpected source entry: {name}")
        content=p.read_bytes()
        if any(t in content for t in [b"-----BEGIN "+b"PRIVATE KEY",str(Path.home()).encode()+b"/",b"-----BEGIN "+b"RSA PRIVATE KEY"]):
            raise RuntimeError(f"Review before packaging: {name}")
        if re.search(rb"PW7-(?:Boot1|Backup)-[0-9a-f]{6}\b|[0-9a-f]{64}  boot[01]\.img", content, re.I):
            raise RuntimeError(f"Private boot capture receipt in {name}")
        meta=ZipInfo("Zero/"+name,(2026,1,1,0,0,0))
        meta.external_attr=(0o100755 if name in ("Zero-Reader.command", "Zero-USB.command") else 0o100644)<<16
        z.writestr(meta,content,compress_type=ZIP_DEFLATED,compresslevel=9)
with ZipFile(archive) as z:
    assert z.testzip() is None and len(z.namelist())==len(names)
print(f"{archive}: {len(names)} files, {archive.stat().st_size:,} bytes")
