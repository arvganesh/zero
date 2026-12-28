.PHONY: web check check-arm32 panel panel-probe simulator stock browser bench package
web:
	python3 build.py

check:
	cargo fmt --all --check
	cargo test --locked -p reader
	cargo test --locked --release --lib
	cargo clippy --locked --lib --tests --bin preview -- -D warnings
	cargo clippy --locked --target aarch64-unknown-none --bin micro -- -D warnings
	cargo clippy --locked --target aarch64-unknown-linux-musl --bin linux -- -D warnings
	cargo clippy --locked --target wasm32-unknown-unknown --lib -- -D warnings
	python3 -m unittest discover -s tests -p 'test_*.py' -v

# Requires the AO5 development machine and the private DTB, see docs/kernel.md.
check-arm32:
	python3 -m unittest -v stock.arm32.test_gpt stock.arm32.test_private_file stock.arm32.test_user_area
	python3 -m unittest -v stock.arm32.test_kernel_profile stock.arm32.test_critical_content stock.arm32.test_ext_samples stock.arm32.test_user_superblock
	cargo test --locked --lib -p inklab --features ao5-inspect
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features ao5-inspect -- -D warnings
	python3 -m unittest -v qemu.test_storage_trial qemu.test_stock_geometry qemu.test_stock_return qemu.test_stock_repair qemu.test_idle_card
	python3 -m unittest -v qemu.test_warm_return qemu.test_warm_trace
	python3 -m unittest -v qemu.test_guest_return qemu.test_guest_trace
	python3 -m unittest -v qemu.test_remount_return qemu.test_remount_trace qemu.test_recovery_stage
	python3 -m unittest -v qemu.test_watch_return qemu.test_watch_trace
	python3 -m unittest -v qemu.test_dispatch_image qemu.test_dispatch_guest qemu.test_dispatch_return
	python3 -m unittest -v qemu.test_flight_copy qemu.test_flight_return
	python3 -m unittest -v qemu.test_capacity_return stock.arm32.test_boot_capacity
	python3 -m unittest -v qemu.test_toprgu_return qemu.test_pdata_trial qemu.test_msdc_trial qemu.test_inherited_trial
	rustc --edition 2024 --test -Dwarnings src/bin/inherited.rs -o target/inherited-tests
	./target/inherited-tests
	python3 -m unittest -v qemu.test_packed_return stock.arm32.test_reassemble stock.arm32.test_pack_split stock.arm32.test_gzip_piece stock.arm32.test_receipt_check
	python3 -m unittest -v qemu.test_live_return qemu.test_live_mailbox
	python3 -m unittest -v qemu.test_save_return qemu.test_save_trace qemu.test_save_loss qemu.test_loss_trace
	python3 -m unittest -v qemu.test_power_return qemu.test_power_trace qemu.test_standby_return qemu.test_open_standby
	python3 -m unittest -v qemu.test_restore_trial stock.arm32.test_boot_profile stock.arm32.test_restore_check
	python3 -m unittest -v qemu.test_reassembly_trial stock.arm32.test_compare_backup
	python3 -m unittest -v stock.arm32.test_compact_compare stock.arm32.test_compact qemu.test_compact_trial
	python3 -m unittest -v stock.arm32.test_report stock.arm32.test_layout stock.arm32.test_user_mount stock.arm32.test_backup_audit
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features kernel-check,amaro-book -- -D warnings
	mkdir -p target
	rustc --edition 2024 --test runtime/test.rs -o target/runtime-tests
	target/runtime-tests
	python3 qemu/test_scheduler.py -v
	python3 -m unittest qemu.test_fault_record qemu.test_fault_trial -v
	python3 -m unittest qemu.test_ao5_dma qemu.test_iova_trial -v
	python3 -m unittest qemu.test_dma_trial qemu.test_pmic_ownership -v
	python3 qemu/test_arm32.py -v
	python3 qemu/test_native_faults.py -v
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features high-ram -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features high-ram,bellatrix-mdp -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-stock-return -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-boot-watch -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-live-watch -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-live-journal -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-live-power -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-lid -- -D warnings
	python3 -m unittest qemu.test_high_map qemu.test_high_trial qemu.test_high_isolation qemu.test_high_mdp_guest -v
	python3 -m unittest qemu.test_ram_map qemu.test_ram_guest qemu.test_ram_shelf -v
	python3 -m unittest qemu.test_readiness qemu.test_readiness_hw qemu.test_native_image -v
	python3 -m unittest qemu.test_battery qemu.test_low_battery qemu.test_cover qemu.test_ko_exit -v
	python3 -m unittest qemu.test_lid_map qemu.test_lid_trial -v
	python3 -m unittest qemu.test_light_model qemu.test_light_map qemu.test_light_profile qemu.test_frontlight -v
	python3 -m unittest qemu.test_usb_map qemu.test_usb_books qemu.test_usb_live qemu.test_usb_fault -v
	python3 -m unittest qemu.test_connector_map qemu.test_connector_admission qemu.test_detector_ownership qemu.test_detector_trace qemu.test_cable_trial qemu.test_cable_view -v
	cargo test --locked --release --features bellatrix-cable --lib
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features bellatrix-cable -- -D warnings
	cargo test --locked --release --features bellatrix-reader --lib
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features bellatrix-usb -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features bellatrix-reader -- -D warnings
	python3 -m unittest qemu.test_pmic_map qemu.test_pmic_trial -v
	cargo test --locked --release --features bellatrix-power --lib pmic_status
	python3 qemu/test_boot.py -v
	python3 qemu/test_entry.py -v
	python3 -m unittest qemu.test_return_elf qemu.test_return_map qemu.test_return_trial -v
	python3 -m unittest qemu.test_startup_wait qemu.test_handoff_trial qemu.test_irq_map qemu.test_irq_trial -v
	python3 qemu/test_watchdog.py -v
	python3 -m unittest -v qemu.test_boot_once qemu.test_watchdog_map
	rustc --edition 2024 --test -Dwarnings qemu/slot_logic.rs -o target/slot-tests
	target/slot-tests
	python3 -m unittest -v qemu.test_slot_map qemu.test_slot_watch qemu.test_slot_trial
	python3 -m unittest -v qemu.test_retained qemu.test_retained_guest qemu.test_retained_trial
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-journal -- -D warnings
	cargo clippy --locked --release --bin micro --target armv7a-none-eabi --features sim-read-only -- -D warnings
	python3 -m unittest -v qemu.test_frozen_shelf
	python3 -m unittest -v qemu.test_cold_store qemu.test_change_shelf qemu.test_journal_device qemu.test_nvm_guest qemu.test_cold_trial
	rustc --edition 2024 --test -Dwarnings qemu/user_ext4.rs -o target/user-ext4-tests
	target/user-ext4-tests
	python3 -m unittest -v qemu.test_user_fixture qemu.test_user_trial
	cargo test --locked --release --features amaro --lib touch_report
	python3 -m unittest qemu.test_touch_map qemu.test_touch_trial -v
	python3 qemu/test_cross_display.py -v
	cargo test --locked --release --lib display_completion
	python3 -m unittest qemu.test_panel_power_map qemu.test_panel_power qemu.test_wrot_trial qemu.test_panel_watch qemu.test_panel_journal -v
	python3 -m unittest qemu.test_display_map qemu.test_panel_trial qemu.test_ko_panel -v
	python3 qemu/test_power.py -v
	python3 qemu/test_persistence.py -v
	cargo test --locked --release --features ram-shelf --lib journal
	python3 -m unittest qemu.test_journal qemu.test_journal_boot qemu.test_commit_trial -v
	python3 qemu/test_room.py -v

panel:
	cargo test --locked --release --manifest-path panel/Cargo.toml
	cargo clippy --locked --manifest-path panel/Cargo.toml --all-targets -- -D warnings
	cargo build --locked --release --target aarch64-unknown-none --manifest-path panel/Cargo.toml

panel-probe: panel
	python3 panel/probe/run.py

simulator: web
	node tests/panel.cjs
	node tests/simulator.cjs

stock: web
	python3 stock_trial.py --build
	node tests/stock.cjs
	node tests/identify.mjs
	python3 -m unittest discover -s tests -p 'test_stock_trial.py'

browser: web
	node tests/browser.mjs

bench:
	python3 run.py all --runs 6 --out target/recheck
	python3 report.py target/recheck

package: web
	python3 package_source.py
