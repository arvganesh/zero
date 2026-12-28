"""Check the published AO5 snapshot without private files, a device or QEMU.

These are consistency tests of the recorded evidence. They cannot authenticate
a report, retest a reader binary, or authorize a hardware installation.
"""
import hashlib
import json
from pathlib import Path
import unittest


REPORT = Path(__file__).resolve().parents[1] / "docs/zero-readiness.json"
USER_BYTES = 15_758_000_128
PARTITIONS = set(range(1, 11))


class ReleaseEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(REPORT.read_bytes())

    def test_simulated_success_leaves_physical_boot_unverified(self):
        data = self.data
        self.assertEqual(data["simulation"], "passed")
        self.assertEqual(data["decision"], "DO NOT FLASH")
        self.assertIs(data["hardware_ready"], False)
        self.assertEqual(data["temporary_boot"], "unverified")
        self.assertEqual(data["recovery"], "unverified")
        for name in ("slot_restore", "user_store"):
            self.assertIs(data[name]["physical_recovery_verified"], False)
        self.assertIs(data["cold_progress"]["physical_power_loss_verified"], False)

    def test_compact_trial_uses_no_physical_backup_data(self):
        trial = json.loads(REPORT.with_name("compact-trial.json").read_bytes())
        self.assertEqual(trial["simulation"], "passed")
        self.assertIs(trial["synthetic"], True)
        self.assertIs(trial["hardware_ready"], False)
        self.assertEqual(trial["recovery"], "unverified")
        self.assertEqual(trial["verified_backup_bytes"], 0)
        self.assertEqual(trial["user_area_bytes"], USER_BYTES)
        self.assertEqual((trial["final_sector"] + 1) * 512, USER_BYTES)
        self.assertEqual(trial["payload_bytes"], (22 << 20) + 33 * 512)
        self.assertEqual(trial["receipt_bytes"], 326)
        self.assertEqual((trial["regions"], trial["source_rereads"]), (4, 4))
        self.assertIs(trial["denied_without_disk_group"], True)
        self.assertEqual(trial["denied_output_files"], 0)
        self.assertIs(trial["checksums_matched"], True)

    def test_generated_restore_reports_reject_stale_and_reversed_data(self):
        trial = json.loads(REPORT.with_name("restore-check.json").read_bytes())
        self.assertEqual(trial["simulation"], "passed")
        for key in ("synthetic", "stale_file_changed", "corrected_file_matched",
                    "both_filesystem_checks_passed"):
            self.assertIs(trial[key], True)
        self.assertEqual(trial["stale_sector_bytes"], 512)
        self.assertEqual(trial["verified_backup_bytes"], 0)
        self.assertIs(trial["hardware_ready"], False)
        self.assertEqual(trial["recovery"], "unverified")
        self.assertNotRegex(json.dumps(trial), r"/|[0-9a-f]{64}|mmcblk0")
        for name, regions in (("stale", ["p10 userdata"]), ("swapped", ["boot0", "boot1"]),
                              ("corrected", [])):
            row = trial[name]
            self.assertEqual(row["comparison"], "different" if regions else "matched")
            self.assertEqual(row["different_regions"], regions)
            self.assertIs(row["boot_pair_reversed"], name == "swapped")
            self.assertEqual(row["user_area_bytes"], USER_BYTES)
            self.assertEqual(row["boot_area_bytes"], 8 << 20)
            self.assertEqual(row["compared_bytes"], USER_BYTES + (8 << 20))
            self.assertEqual(row["gpt"], "both checked")
            self.assertEqual(row["receipts"], "all checked")
            self.assertEqual(row["recovery"], "unverified")
            self.assertEqual(row["origin"], "unverified")
            for key in ("review_required", "known_fixture_detected", "complete_user_area"):
                self.assertIs(row[key], True)
            for key in ("independent_readback_verified", "payload_validity_verified", "hardware_ready"):
                self.assertIs(row[key], False)
            for side in ("before", "readback"):
                self.assertIn("generated test disk identifier", row["content_warnings"][side])
                profile = row["boot_profiles"][side]
                self.assertEqual(profile["status"], "review")
                self.assertIs(profile["hardware_ready"], False)
                self.assertIs(profile["firmware_version_verified"], False)
                self.assertEqual(profile["components"], dict.fromkeys(("bl2", "u_boot", "tee", "quickboot"), "different"))
                self.assertTrue(set(profile["warnings"]).issubset(row["content_warnings"][side]))

    def test_layout_and_coverage_are_separate(self):
        disk = self.data["partitions"]
        self.assertEqual(disk["physical_bytes"], USER_BYTES)
        self.assertEqual(disk["physical_count"], len(PARTITIONS))
        self.assertEqual(disk["simulated_bytes"] - USER_BYTES, disk["overflow_bytes"])
        self.assertGreater(disk["overflow_bytes"], 0)
        self.assertIs(disk["writable_space_verified"], False)
        self.assertIs(disk["full_image"]["fits_capacity"], False)
        overlap = disk["full_image"]["overlap_bytes"]
        self.assertEqual({int(k) for k, n in overlap.items() if n > 0}, PARTITIONS)
        self.assertEqual(disk["overlap_bytes"]["boot container"], {"8": 4 << 20})
        backup = self.data["backups"]
        self.assertEqual(set(backup["areas"]), {"boot0", "boot1"})
        for area in backup["areas"].values():
            self.assertEqual(area["expected_bytes"], 4 << 20)
            self.assertEqual(area["agreement"], "matched")
            self.assertEqual(area["retained_copy"], "verified")
        user = backup["user_area"]
        self.assertEqual(user["verified_bytes"], backup["user_area_verified_bytes"])
        self.assertEqual(user["verified_bytes"] + user["missing_bytes"], USER_BYTES)
        self.assertEqual(user["partitions_verified"], backup["numbered_partitions_verified"])
        self.assertEqual(set(user["missing_partitions"]), PARTITIONS - set(user["partitions_verified"]))
        self.assertEqual(user["missing_bytes"], USER_BYTES)
        self.assertEqual(user["partitions_verified"], [])
        self.assertIs(user["complete"], False)

    def test_synthetic_disks_do_not_count_as_backups(self):
        for key in ("stock_geometry", "reassembly"):
            row = self.data[key]
            self.assertIs(row["synthetic"], True)
            self.assertIs(row["hardware_ready"], False)
            self.assertEqual(row["verified_backup_bytes"], 0)
            self.assertEqual(row["recovery"], "unverified")
        boot = self.data["stock_geometry"]
        self.assertEqual(boot["user_area_bytes"], USER_BYTES)
        self.assertEqual(boot["blank"]["user_store"], "mount failed")
        self.assertEqual(boot["ext4"]["user_store"], "mounted")
        self.assertEqual(boot["ext4"]["overlay_write_partitions"], [10])
        for case in ("blank", "ext4"):
            self.assertIs(boot[case]["base_unchanged"], True)
        rebuilt = self.data["reassembly"]
        self.assertEqual(rebuilt["replayed_bytes"], USER_BYTES)
        self.assertIs(rebuilt["late_corruption_rejected"], True)
        self.assertIs(rebuilt["published_on_failure"], False)

    def test_panel_power_observations(self):
        evidence = json.loads(REPORT.with_name("panel-power.json").read_bytes())
        self.assertEqual(evidence["evidence"], "matched")
        self.assertTrue(evidence["review_required"] and evidence["timing_changed"])
        self.assertTrue(evidence["sw_hgd_defaulted"] and evidence["selected_path_consistent"])
        self.assertEqual(evidence["waveform_partition"], 2)
        self.assertEqual(evidence["waveform_bytes_checked"], 0)
        for key in ("power_good_verified", "power_off_verified", "temperature_verified",
                    "driver_match_verified", "physical_output_allowed", "hardware_ready"):
            self.assertIs(evidence[key], False)
        route = evidence["route"]
        self.assertEqual(route["i2c"]["chip"], "FP9937")
        self.assertEqual(route["supply"]["regulator"], "LDO4")
        self.assertEqual(route["enable"]["provider"], "BD71828")
        self.assertEqual(route["enable"]["name"], "EPDEN")
        for key in ("sequencing_verified", "calibration_verified", "waveform_verified", "hardware_ready"):
            self.assertIs(route[key], False)
        self.assertEqual((route["xon_len"], evidence["before_probe"]["xon_len"],
                          evidence["during_probe"]["xon_len"]), (2510, 2510, 2500))
        self.assertNotRegex(json.dumps(evidence), r"/|vcom|[0-9a-f]{64}|[.]gz")

    def test_stock_watchdog_and_late_discards(self):
        report = json.loads(REPORT.with_name("toprgu-return.json").read_bytes())
        paired = json.loads(REPORT.with_name("pdata-trial.json").read_bytes())
        for source in (report, paired):
            self.assertEqual(source["simulation"], "passed")
            self.assertIs(source["synthetic"], True)
            self.assertIs(source["hardware_ready"], False)
            self.assertIs(source["home_verified"], False)
            self.assertEqual(source["verified_backup_bytes"], 0)
            self.assertEqual((source["temporary_boot"], source["recovery"]), ("unverified", "unverified"))
            self.assertEqual(source["firmware"], "5.20.3")
            self.assertEqual(source["user_area_bytes"], USER_BYTES)
        self.assertIs(report["hardware_expiry_verified"], False)
        self.assertRegex(report["reader_sha256"], "^[0-9a-f]{64}$")
        self.assertEqual(set(report["cases"]), {"control", "confirmed", "expired"})
        for key, row in report["cases"].items():
            direct = key == "control"
            self.assertIs(row["base_unchanged"], True)
            self.assertEqual((row["host_resets"], row["guest_resets"]), (int(direct), int(not direct)))
            self.assertEqual(row["watchdogs"], int(key == "expired"))
            self.assertEqual(len(row["boots"]), 2 if direct else 1)
            if not direct:
                self.assertEqual(row["reader_io"]["msdc_mmio"], 0)
                self.assertEqual(row["reader_io"]["guest_block_writes"], 0)
                reset = row["boots"][0]["reset_ns"]
                if key == "expired":
                    self.assertTrue(6e9 <= row["expiry_ns"] <= reset < 7e9)
                else:
                    self.assertTrue(0 < reset < 31e9)
            for index, boot in enumerate(row["boots"]):
                self.assertEqual(dict(boot["early"], base_unchanged=True), self.data["stock_geometry"]["ext4"])
                self.assertIs(boot["sys99"], True)
                self.assertEqual(boot["hardware_tree"]["status_changes"], 7)
                self.assertEqual(boot["boot_areas"], [4194304]*2)
                self.assertEqual(boot["final"]["due"], boot["reload_ns"][-1] + 31_000_000_000)
                self.assertGreaterEqual(boot["final"]["now"] - boot["mounted"]["now"], 35_000_000_000)
                self.assertEqual(len(boot["worker_us"]), 2)
                self.assertTrue(all(14000000 < t < 17000000 for t in boot["worker_us"]))
                self.assertEqual(boot["final"]["trim_commands"] - boot["mounted"]["trim_commands"],
                                 0 if index else 25)
                self.assertEqual(set(boot["late"]), {"5","9","10"} if index else {"5","7","9","10"})
                for part, size in (("5", 512), ("7", 1024), ("9", 512)):
                    if not index:
                        self.assertEqual(boot["late"][part]["discard"]["unique_bytes"], size << 20)
        self.assertIs(paired["reader_launched"], False)
        self.assertIs(paired["continuous"], True)
        self.assertEqual(paired["tcg_mode"], "multi")
        self.assertEqual(paired["disk_difference_bytes"], 1)
        self.assertEqual(set(paired["cases"]), {"present", "absent"})
        for key, row in paired["cases"].items():
            missing = key == "absent"
            self.assertIs(row["base_unchanged"], True)
            self.assertIs(row["boot"]["version_created"], missing)
            self.assertIs(row["boot"]["sys99"], True)
            self.assertEqual(row["boot"]["library_blocks_read"],
                             {"libenvload": True, "libnih": True, "libdbus": True})
            self.assertEqual(row["boot"]["late"]["9"]["discard"]["unique_bytes"], 512 << 20)
            if missing:
                self.assertEqual(row["boot"]["late"]["7"]["discard"]["unique_bytes"], 1 << 30)
            self.assertIs(row["boot"]["pdata_created"], False)
            self.assertEqual(row["snapshot_samples"], ["zero" if missing else "unchanged"] * 3)
            self.assertEqual("7" in row["boot"]["late"], missing)
            self.assertEqual(row["boot"]["final"]["trim_commands"], 18 if missing else 7)

    def test_first_page_comparison(self):
        report = json.loads(REPORT.with_name("msdc-trial.json").read_bytes())
        self.assertIs(report["synthetic"], True)
        self.assertFalse(report["hardware_ready"] or report["home_verified"] or report["verified_backup_bytes"])
        self.assertEqual(report["recovery"], "unverified")
        self.assertEqual(report["temporary_boot"], "unverified")
        for key, narrow in (("legacy", (0, 0)), ("corrected", (24, 16))):
            group = report[key]
            self.assertIs(group["base_unchanged"], True)
            self.assertEqual(len(group["early"]), 6)
            control = group["control"]
            self.assertTrue(control["cpu_stopped"])
            self.assertEqual(control["neighbor"]["length"], 24)
            self.assertEqual(control["first"]["inode"], 29620)
            self.assertEqual(control["first"]["word"], 0x100018)
            self.assertEqual((control["first"]["length"], control["first"]["name_length"]), narrow)
            self.assertEqual(control["first"]["in_ram"], key == "corrected")
        old, new = report["legacy"], report["corrected"]
        failures = [row for row in old["early"] if row["outcome"] != "sy51"]
        self.assertEqual(len(failures), 2)
        self.assertEqual({row["page_zero"][0] for row in failures}, {314939, 314880})
        for row in failures:
            self.assertTrue(row["loader_failure"] and row["kernel_panic"])
            self.assertEqual(sum(x["count"] for x in row["rejected_fields"]), 12)
            self.assertEqual({x["width"] for x in row["rejected_fields"]}, {1, 2})
            self.assertTrue(all(x["directory_value"] for x in row["rejected_fields"]))
        self.assertTrue(all(row["outcome"] == "sy51" for row in new["early"]))
        self.assertTrue(new["late"]["boot"]["sys99"])
        returns = report["reader_returns"]
        base = json.loads(REPORT.with_name("toprgu-return.json").read_bytes())
        self.assertEqual(returns["reader_sha256"], base["reader_sha256"])
        self.assertEqual(set(returns["cases"]), {"confirmed", "expired"})
        for key, case in returns["cases"].items():
            state = case["result"]
            self.assertEqual(state["reader_io"]["guest_block_writes"], 0)
            self.assertEqual(state["reader_io"]["guest_block_reads"], 0)
            self.assertEqual((state["guest_resets"], state["host_resets"]), (1, 0))
            self.assertEqual(state["watchdogs"], int(key == "expired"))
            self.assertTrue(state["boots"][0]["sys99"])
            self.assertEqual(state["boots"][0]["final"]["trim_commands"], 25)
        for row in new["early"] + [new["late"]] + [c["reads"] for c in returns["cases"].values()]:
            self.assertEqual(row["rejected_fields"], [])
            self.assertGreater(row["segments"], 0)
            self.assertEqual(row["system_writes"], 0)
            self.assertTrue(row["immediate_readback_matches"] and row["dma_matches_archive"])

    def test_inherited_watchdog_depends_on_foreground_progress(self):
        report = json.loads(REPORT.with_name("inherited-trial.json").read_bytes())
        self.assertEqual(report["profile"], "sim-toprgu")
        self.assertTrue(report["synthetic"] and report["base_unchanged"])
        self.assertFalse(report["hardware_ready"] or report["hardware_expiry_verified"] or report["home_verified"])
        self.assertEqual((report["temporary_boot"], report["recovery"]), ("unverified", "unverified"))
        self.assertEqual(report["verified_backup_bytes"], 0)
        self.assertNotEqual(report["reader_sha256"], report["fixture_sha256"])
        cases = report["cases"]
        self.assertEqual(set(cases), {"off", "missing", "damaged", "healthy", "frozen", "display"})
        sec = 10**9
        for name, case in cases.items():
            with self.subTest(case=name):
                self.assertEqual(case["host_resets"], 0)
                for key in ("guest_block_reads", "guest_block_writes", "msdc_mmio"):
                    self.assertEqual(case["reader_io"][key], 0)
                reloads = case["reload_ns"]
                self.assertEqual(len(reloads), {"healthy": 4, "frozen": 2}.get(name, 0))
                self.assertEqual(case["register_reads"], 2 if name == "off" else 2*len(reloads))
                if name in ("off", "missing", "damaged"):
                    self.assertEqual(case["guest_resets"], 0)
                    self.assertNotIn("stock", case)
                    continue
                self.assertEqual(case["guest_resets"], 1)
                self.assertTrue(case["reads"]["dma_matches_archive"])
                self.assertEqual(case["reads"]["system_writes"], 0)
                stock = case["stock"]
                self.assertTrue(stock["sys99"])
                self.assertEqual(len(stock["worker_us"]), 4 if name == "display" else 2)
                self.assertEqual(stock["final"]["trim_commands"], 25)
                self.assertEqual(sum(p["discard"]["unique_bytes"] for p in stock["late"].values()), 2 << 30)
                if name == "healthy":
                    self.assertEqual(case["watchdogs"], 0)
                    start, end = case["sleep"]
                    self.assertGreaterEqual(end["now"]-start["now"], 35*sec)
                    self.assertLess(stock["reset_ns"], reloads[-1]+31*sec)
                else:
                    self.assertEqual(case["watchdogs"], 1)
                    deadline = reloads[-1]+31*sec if reloads else 6*sec
                    self.assertLessEqual(deadline, case["expiry_ns"])
                    self.assertLessEqual(case["expiry_ns"], stock["reset_ns"])
                    self.assertLess(stock["reset_ns"], deadline+sec)
        self.assertEqual(cases["display"]["frames"], 0)
        self.assertLess(cases["frozen"]["reload_ns"][-1], cases["frozen"]["stall"]["frozen_ns"])

    def test_watchdog_on_unconfirmed_display(self):
        cases = json.loads(REPORT.with_name("panel-watch.json").read_bytes())
        self.assertEqual(set(cases), {"startup", "wake", "healthy"})
        digest = cases["healthy"]["reader_sha256"]
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        for name, frames in (("startup", 0), ("wake", 7), ("healthy", 11)):
            with self.subTest(phase=name):
                result = cases[name]
                healthy = name == "healthy"
                self.assertEqual(result["phase"], name)
                self.assertEqual(result["reader_sha256"], digest)
                self.assertEqual(result["simulation"], "passed")
                self.assertEqual(result["profile"], "sim-live-watch")
                self.assertIs(result["synthetic"], True)
                self.assertIs(result["hardware_ready"], False)
                self.assertIs(result["physical_fallback_verified"], False)
                self.assertEqual(result["verified_backup_bytes"], 0)
                self.assertEqual(result["temporary_boot"], "unverified")
                self.assertEqual(result["recovery"], "unverified")
                self.assertEqual(result["firmware"], "5.20.3")
                self.assertEqual(result["boot_model"], dict(boot_area_bytes=4 << 20, in_memory=True))
                self.assertEqual(result["linux_boot_areas"], [4 << 20] * 2)
                self.assertEqual(result["stock"], self.data["stock_geometry"]["ext4"])
                self.assertEqual(result["confirmed_frames"], frames)
                self.assertIs(result["wake_confirmed"], healthy)
                self.assertEqual(result["guest_resets"], 1)
                self.assertEqual(result["host_resets"], 0)
                self.assertEqual(result["watchdog_events"], int(not healthy))
                for key in ("guest_block_reads", "guest_block_writes", "msdc_mmio"):
                    self.assertEqual(result["io"][key], 0)
                timer = result["timer"]
                self.assertEqual(timer["arms"], 1)
                self.assertEqual(timer["acknowledgments"], int(name != "startup"))
                self.assertEqual(timer["expirations"], int(not healthy))
                self.assertIs(timer["pending_after_reset"], False)
                self.assertLessEqual(timer["last_check_ns"], timer["reset_ns"])
                if healthy:
                    seen = result["observed"]
                    self.assertIs(seen["wake_same_frame"], True)
                    self.assertEqual((seen["page"], seen["bookmarks"]), (2, 1))
                    self.assertGreaterEqual(seen["idle_ns"], 118_000_000_000)
                else:
                    self.assertIs(result["buffers_unchanged"], True)
                    self.assertTrue(0 < timer["fault_ns"] < timer["last_check_ns"])
                    if name == "startup":
                        self.assertEqual(timer["pulses"], 0)
                        self.assertLess(timer["fault_ns"], 4_000_000_000)
                    else:
                        self.assertGreaterEqual(timer["pulses_before_fault"], 3)

    def test_bookmark_survives_rejected_page_and_cold_launch(self):
        data = json.loads(REPORT.with_name("panel-journal.json").read_bytes())
        old = json.loads(REPORT.with_name("save-return.json").read_bytes())["cases"]["saved"]
        first, second = data["fault"], data["reopen"]
        self.assertEqual(data["profile"], "sim-live-journal")
        self.assertIs(data["hardware_ready"], False)
        self.assertIs(data["physical_fallback_verified"], False)
        self.assertIs(data["synthetic"], True)
        self.assertEqual((data["page"], data["bookmarks"], data["generation"]), (2, 1, 3))
        self.assertEqual(first["prior_sha256"], old["prior_sha256"])
        self.assertEqual(first["after_sha256"], second["prior_sha256"])
        self.assertEqual(second["prior_sha256"], second["after_sha256"])
        self.assertLess(first["fault_ns"], first["last_check_ns"])
        for case, writes, watchdog in ((first, 3, 1), (second, 0, 0)):
            self.assertEqual(case["stock"], self.data["stock_geometry"]["ext4"])
            self.assertEqual(case["linux_boot_areas"], [4 << 20] * 2)
            self.assertEqual(case["marked_frame"], old["marked_frame"])
            self.assertEqual(case["after_sha256"], old["after_sha256"])
            self.assertEqual(case["watchdog_events"], watchdog)
            self.assertEqual(case["guest_resets"], 1)
            self.assertEqual(case["journal"]["writes"], writes)
            self.assertEqual(case["journal"]["flushes"], writes)
            self.assertEqual(case["io"]["journal_write_bytes"], 512 * writes)
            self.assertEqual(case["io"]["guest_block_writes"], 0)

    def test_panel_writeback_and_updated_stock_return(self):
        data = json.loads(REPORT.with_name("panel-return.json").read_bytes())
        wrot = data["wrot_trial"]
        self.assertEqual(wrot["simulation"], "passed")
        self.assertTrue(wrot["synthetic"])
        self.assertIs(wrot["hardware_ready"], False)
        self.assertIs(wrot["display_power_verified"], False)
        self.assertEqual(wrot["recovery"], "unverified")
        self.assertEqual(wrot["plane_bytes"], 1272 * 1696)
        self.assertEqual(wrot["mmc_events"], 0)
        self.assertEqual(wrot["cases"], {
            name: dict(confirmed=i, fault=i != 4, unchanged_after_fault=True if i != 4 else None)
            for i, name in enumerate(("open", "close", "wake", "control"), 1)})
        restart = data["stock_return"]
        self.assertEqual(wrot["reader_sha256"], restart["reader_sha256"])
        self.assertRegex(wrot["reader_sha256"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(restart["reader_sha256"], self.data["stock_return"]["reader_sha256"])
        self.check_cold_return(restart)
        self.assertEqual(data["panel_trial"], self.data["panel_trial"])
        comparison = data["independent_display"]
        old = self.data["independent_display"]
        self.assertRegex(comparison["mdp_sha256"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(comparison["mdp_sha256"], old["mdp_sha256"])
        self.assertEqual(comparison, dict(old, mdp_sha256=comparison["mdp_sha256"]))
        self.assertEqual(comparison["screens"], 10)
        self.assertEqual(comparison["frames"]["next"], comparison["frames"]["wake"])

    def test_stock_starts_after_three_host_controlled_stops(self):
        self.check_cold_return(self.data["stock_return"])

    def check_cold_return(self, restart):
        self.assertIs(restart["synthetic"], True)
        self.assertIs(restart["hardware_ready"], False)
        self.assertIs(restart["physical_ownership_verified"], False)
        self.assertIs(restart["host_selected"], True)
        self.assertIs(restart["fresh_vm"], True)
        self.assertEqual(restart["recovery"], "unverified")
        self.assertEqual(restart["temporary_boot"], "unverified")
        self.assertEqual(restart["verified_backup_bytes"], 0)
        self.assertEqual(restart["kernel_overlaps"], [])
        self.assertEqual(restart["user_area_bytes"], USER_BYTES)
        self.assertEqual(restart["dtb_shortfall"], 128)
        self.assertEqual(restart["protected_bank_bytes"], 48 << 20)
        self.assertEqual(restart["entry"], 0x46008000)
        self.assertEqual(restart["staging"], 0x47000000)
        self.assertEqual(restart["mdp_output"], 0x47400000)
        self.assertNotIn(restart["reader_sha256"], (self.data["high_ram"]["reader_sha256"],
                                                  self.data["independent_display"]["mdp_sha256"]))
        probe = restart["controls"]
        self.assertEqual((probe["reads"], probe["writes"], probe["controller_windows"]), (2, 1, 2))
        self.assertIs(probe["readback_matched"], True)
        self.assertIs(probe["base_sector_unchanged"], True)
        cases = restart["cases"]
        self.assertEqual(set(cases), {"reading", "stalled", "refused"})
        for name, pair in cases.items():
            with self.subTest(case=name):
                self.assertIs(pair["same_base"], True)
                self.assertIs(pair["checked_before_stock"], True)
                self.assertEqual(pair["stock"], self.data["stock_geometry"]["ext4"])
                zero = pair["zero"]
                self.assertIs(zero["first_bank_unchanged_after_load"], True)
                self.assertIs(zero["host_stopped"], True)
                self.assertEqual(zero["resets"], 0)
                self.assertEqual(zero["trial_sha256"] == restart["reader_sha256"], name != "stalled")
                trace = zero["io"]
                self.assertEqual(trace["snapshot_setup_writes"], 2)
                self.assertEqual((trace["guest_block_reads"], trace["guest_block_writes"],
                                  trace["msdc_mmio"]), (0, 0, 0))
        self.assertEqual(cases["refused"]["zero"]["rejection"], 7)
        self.assertEqual(cases["stalled"]["zero"]["stall_pc"], restart["entry"])
        self.assertEqual(cases["stalled"]["zero"]["running_samples"], 3)
        self.assertEqual(cases["reading"]["zero"]["frames"], 7)
        self.assertIs(cases["reading"]["zero"]["wake_matched"], True)

    def test_one_vm_reset_matches_the_two_vm_control(self):
        same = json.loads(REPORT.with_name("same-vm-reset.json").read_bytes())
        control = self.data["stock_return"]
        self.assertEqual(same["simulation"], "passed")
        self.assertIs(same["synthetic"], True)
        self.assertEqual(same["reset"], "host-qmp-system-reset")
        self.assertEqual(same["user_area_bytes"], USER_BYTES)
        self.assertEqual(same["firmware"], control["firmware"])
        self.assertEqual(same["reader_sha256"], control["reader_sha256"])
        self.assertEqual(same["recovery"], "unverified")
        self.assertEqual(same["temporary_boot"], "unverified")
        self.assertEqual(same["verified_backup_bytes"], 0)
        for key in ("hardware_ready", "automatic_fallback_verified", "fresh_vm_between_stages"):
            self.assertIs(same[key], False)
        self.assertEqual(set(same["cases"]), {"refused", "stalled", "reading"})
        for name, case in same["cases"].items():
            with self.subTest(name=name):
                self.assertEqual(case["stock"], self.data["stock_geometry"]["ext4"])
                for key in ("same_overlay", "first_bank_restored", "firmware_unchanged", "panel_retained"):
                    self.assertIs(case[key], True)
                self.assertEqual(case["host_resets"], 1)
                self.assertEqual(case["reset_pc"], 0x40001000)
                self.assertEqual(case["writebacks_after_reset"], 0)
                baseline = control["cases"][name]["zero"]
                zero = case["zero"]
                for key in set(baseline) - {"io", "touch_transfers", "first_bank_unchanged_after_load",
                                            "resets", "host_stopped"}:
                    self.assertEqual(zero[key], baseline[key])
                for key, value in baseline["io"].items():
                    self.assertEqual(zero["io"][key], value)
                if name == "reading":
                    self.assertGreater(zero["io"]["touch_transfers"], 2)

    def test_reader_initiated_restart_and_normal_quit_are_distinct(self):
        guest = json.loads(REPORT.with_name("guest-return.json").read_bytes())
        self.assertEqual(guest["simulation"], "passed")
        self.assertIs(guest["synthetic"], True)
        self.assertEqual(guest["profile"], "sim-stock-return")
        self.assertEqual(guest["user_area_bytes"], USER_BYTES)
        self.assertEqual(guest["firmware"], self.data["stock_geometry"]["firmware"])
        self.assertEqual(guest["stock"], self.data["stock_geometry"]["ext4"])
        self.assertRegex(guest["reader_sha256"], "^[0-9a-f]{64}$")
        self.assertNotEqual(guest["reader_sha256"], self.data["stock_return"]["reader_sha256"])
        self.assertEqual(guest["reset"], "PSCI SYSTEM_RESET")
        self.assertEqual((guest["guest_resets"], guest["host_resets"]), (1, 0))
        self.assertEqual((guest["frames"], guest["last_page"], guest["bookmarks"]), (14, 2, 1))
        for key in ("same_overlay", "cancelled_to_same_home", "wake_cancelled_restart"):
            self.assertIs(guest[key], True)
        control = guest["quit_control"]
        self.assertIs(control["poweroff"], True)
        self.assertIs(control["base_unchanged"], True)
        self.assertEqual((control["guest_resets"], control["frames"]), (0, 2))
        for trace in (guest["io"], control["io"]):
            self.assertEqual(trace["snapshot_setup_writes"], 2)
            self.assertEqual((trace["msdc_mmio"], trace["guest_block_reads"], trace["guest_block_writes"]),
                             (0, 0, 0))
            self.assertGreater(trace["touch_transfers"], 2)
            self.assertIs(trace["hardware_ready"], False)
        self.assertIs(guest["hardware_ready"], False)
        self.assertIs(guest["automatic_fallback_verified"], False)
        self.assertEqual(guest["verified_backup_bytes"], 0)
        self.assertEqual((guest["recovery"], guest["temporary_boot"]), ("unverified", "unverified"))

    def test_automatic_startup_return_matches_stock(self):
        report = json.loads(REPORT.with_name("boot-watch.json").read_bytes())
        guest = json.loads(REPORT.with_name("guest-return.json").read_bytes())
        self.assertEqual(report["profile"], "sim-boot-watch")
        self.assertEqual(report["firmware"], self.data["stock_geometry"]["firmware"])
        self.assertEqual(report["user_area_bytes"], USER_BYTES)
        self.assertEqual(report["control_sha256"], guest["reader_sha256"])
        self.assertRegex(report["reader_sha256"], "^[0-9a-f]{64}$")
        self.assertNotEqual(report["reader_sha256"], report["control_sha256"])
        self.assertEqual(report["timer"], "one-shot QEMU virtual clock")
        self.assertEqual((report["host_resets"], report["verified_backup_bytes"]), (0, 0))
        self.assertIs(report["automatic_hardware_fallback_verified"], False)
        self.assertEqual((report["recovery"], report["temporary_boot"]), ("unverified", "unverified"))
        expected = {"stalled": (1000, 0), "waiting": (1000, 0), "refused": (1000, 0),
                    "missing": (4000, 2), "stale": (4000, 2), "ready": (4000, 14), "early": (10000, 3)}
        self.assertEqual(set(report["cases"]), set(expected))
        for name, (budget, frames) in expected.items():
            with self.subTest(case=name):
                row = report["cases"][name]
                timer = row["timer"]
                expired = int(name not in ("ready", "early"))
                self.assertEqual(row["stock"], self.data["stock_geometry"]["ext4"])
                self.assertEqual((row["frames"], row["guest_resets"], row["watchdog_events"]),
                                 (frames, 1, expired))
                self.assertEqual((timer["arms"], timer["budget_ms"], timer["accepted"], timer["expirations"]),
                                 (1, budget, int(name == "ready"), expired))
                self.assertIs(timer["pending_after_reset"], False)
                self.assertGreater(timer["reset_elapsed_ns"], 0)
                self.assertGreater(timer["stock_observed_ns"], 0)
                if name == "early":
                    self.assertIsNone(timer["decision_elapsed_ns"])
                    self.assertLess(timer["reset_elapsed_ns"], budget * 1_000_000)
                else:
                    self.assertLessEqual(budget * 1_000_000, timer["decision_elapsed_ns"])
                    self.assertLessEqual(timer["decision_elapsed_ns"], timer["reset_elapsed_ns"])
                if name not in ("waiting", "stalled"):
                    source = "control_sha256" if name == "missing" else "reader_sha256"
                    self.assertEqual(row["trial_sha256"], report[source])
                io = row["io"]
                self.assertEqual((io["msdc_mmio"], io["guest_block_reads"], io["guest_block_writes"]),
                                 (0, 0, 0))
        bits = json.loads(REPORT.with_name("watch-mailbox.json").read_bytes())
        for item in (report, bits):
            self.assertEqual(item["simulation"], "passed")
            self.assertIs(item["synthetic"], True)
            self.assertIs(item["hardware_ready"], False)
        self.assertEqual((bits["attached_drives"], bits["repeated_expirations"]), (0, 0))
        self.assertEqual((bits["instances"], bits["single_bit_errors_expired"]), (260, 256))
        for key in ("disabled_preserved_memory", "stale_cleared_on_start", "valid_accepted",
                    "missing_expired", "previous_attempt_expired"):
            self.assertIs(bits[key], True)

    def test_guest_loader_and_fallback_before_reader_entry(self):
        report = json.loads(REPORT.with_name("dispatch-return.json").read_bytes())
        previous = json.loads(REPORT.with_name("boot-watch.json").read_bytes())
        for field in ("simulation", "synthetic", "hardware_ready", "temporary_boot", "recovery",
                      "verified_backup_bytes", "profile", "firmware", "user_area_bytes", "host_resets",
                      "reader_sha256"):
            self.assertEqual(report[field], previous[field])
        self.assertIs(report["host_selected"], True)
        self.assertIs(report["physical_ownership_verified"], False)
        self.assertEqual((report["loader_entry"], report["reader_entry"], report["input_start"],
                          report["input_bytes"]), (0x45800000, 0x46008000, 0x4c000000, 20 << 20))
        self.assertEqual((report["kernel_bytes"], report["tree_bytes"], report["shelf_bytes"],
                          report["dtb_shortfall"]), (3 << 20, 86144, 839680, 128))
        expected = dict(ready=(0, 4071552), header=(1, 0), kernel=(2, 0), tree=(3, 0),
                        shelf=(4, 0), bad_copy=(5, 4071552), cut_copy=(6, 1572864))
        cases = report["cases"]
        self.assertEqual(set(cases), set(expected))
        self.assertEqual(len({r["loader_sha256"] for r in cases.values()}), 3)
        for name, (code, copied) in expected.items():
            row = cases[name]
            observed, io, timer = row["observed"], row["io"], row["timer"]
            failed = int(code != 0)
            with self.subTest(case=name):
                self.assertRegex(row["loader_sha256"], "^[0-9a-f]{64}$")
                if code <= 4:
                    self.assertEqual(row["loader_sha256"], cases["ready"]["loader_sha256"])
                self.assertEqual((observed["code"], observed["copied"]), (code, copied))
                self.assertIs(observed["source_unchanged"], True)
                self.assertIs(observed["mailbox_ready"], code == 0)
                self.assertEqual((observed["parked_samples"], observed["pc"]),
                                 (3, 0x45800100) if failed else (0, None))
                self.assertEqual(row["stock"], self.data["stock_geometry"]["ext4"])
                self.assertEqual((row["guest_resets"], row["watchdog_events"], row["frames"]),
                                 (1, failed, 0 if failed else 14))
                self.assertEqual((timer["arms"], timer["expirations"], timer["accepted"]), (1, failed, 1-failed))
                self.assertIs(timer["pending_after_reset"], False)
                self.assertEqual(timer["budget_ms"], 1000 if failed else 4000)
                self.assertGreaterEqual(timer["decision_elapsed_ns"], timer["budget_ms"] * 1_000_000)
                self.assertGreaterEqual(timer["reset_elapsed_ns"], timer["decision_elapsed_ns"])
                self.assertGreater(timer["stock_observed_ns"], 0)
                self.assertEqual((io["snapshot_setup_writes"], io["msdc_mmio"], io["guest_block_reads"],
                                  io["guest_block_writes"]), (2, 0, 0, 0))

    def test_unmodified_loader_is_interrupted_during_all_three_copies(self):
        report = json.loads(REPORT.with_name("flight-return.json").read_bytes())
        prior = json.loads(REPORT.with_name("dispatch-return.json").read_bytes())
        for field in ("simulation", "synthetic", "host_selected", "host_resets", "reader_sha256", "profile",
                      "firmware", "verified_backup_bytes", "user_area_bytes", "hardware_ready", "recovery",
                      "temporary_boot"):
            self.assertEqual(report[field], prior[field])
        self.assertIs(report["physical_watchdog_verified"], False)
        self.assertIs(report["physical_power_loss_verified"], False)
        self.assertEqual(report["host_timeout_ms"], 210000)
        reference = self.data["stock_geometry"]["ext4"]
        self.assertEqual(report["control"]["stock"], reference)
        self.assertEqual(report["control"]["clock_shift"], 0)
        self.assertIn(report["control"]["mmc_before_init"], range(5))
        self.assertTrue(0 < report["control"]["host_wait_ms"] <= 210000)
        phases = {"before": (-1, 80000000), "slow": (0, 30000000), "kernel": (0, 480000000),
                  "tree": (1, 507200000), "shelf": (2, 513600000), "complete": (3, 640000000)}
        self.assertEqual(set(report["cases"]), set(phases))
        for case, (index, deadline) in phases.items():
            row = report["cases"][case]
            with self.subTest(case=case):
                self.assertEqual(row["stock"], reference)
                self.assertEqual(row["loader_sha256"], prior["cases"]["ready"]["loader_sha256"])
                self.assertEqual((row["guest_resets"], row["watchdog_events"]), (1, 1))
                self.assertTrue(0 < row["host_wait_ms"] <= 210000)
                self.assertIn(row["mmc_before_init"], range(5))
                self.assertEqual(row["clock_shift"], 0 if case == "slow" else 4)
                for field in ("input_unchanged", "completion_record_empty", "request_unanswered"):
                    self.assertIs(row[field], True)
                timer, io, progress = row["timer"], row["io"], row["copied"]
                self.assertEqual((timer["arms"], timer["expirations"], timer["accepted"]), (1, 1, 0))
                self.assertIs(timer["armed_after_reset"], False)
                self.assertEqual(timer["budget_ns"], deadline)
                self.assertTrue(deadline <= timer["decision_ns"] <= timer["reset_ns"])
                self.assertGreater(timer["stock_ns"], 0)
                self.assertEqual((io["snapshot_setup_writes"], io["msdc_mmio"], io["guest_block_reads"],
                                  io["guest_block_writes"]), (2, 0, 0, 0))
                self.assertEqual(progress["phase"], "kernel" if case == "slow" else case)
                for k, name in enumerate(("kernel", "tree", "shelf")):
                    low, high = progress[name]
                    full = prior[name + "_bytes"]
                    if k == index:
                        self.assertTrue(0 < low <= high < full)
                        self.assertEqual((low % 4, high % 4), (0, 0))
                    else:
                        self.assertEqual([low, high], [full, full] if k < index else [0, 0])

    def test_restore_simulation_depends_only_on_packed_user_area_and_separate_boot_files(self):
        result = json.loads(REPORT.with_name("packed-return.json").read_bytes())
        self.assertEqual(result["simulation"], "passed")
        for key in ("synthetic", "host_rebuilt", "original_removed_before_rebuild", "whole_digest_matched"):
            self.assertIs(result[key], True)
        for key in ("hardware_ready", "physical_boot_image_used"):
            self.assertIs(result[key], False)
        self.assertEqual(result["verified_backup_bytes"], 0)
        self.assertEqual((result["recovery"], result["temporary_boot"]), ("unverified", "unverified"))
        self.assertEqual(result["firmware"], "5.20.3")
        self.assertEqual(result["user_area_bytes"], 15758000128)
        self.assertTrue(0 < result["compressed_payload_bytes"] < result["user_area_bytes"])
        self.assertEqual(result["synthetic_marked_partitions"], [2, 3, 4, 5, 6, 7, 9])
        self.assertEqual((result["gzip_pieces"], result["partial_sets"], result["raw_pieces_present_at_once"]),
                         (15, 14, 1))
        self.assertEqual((result["gpt_copies_checked"], result["region_receipts_matched"]), (2, 12))
        self.assertEqual(result["stock"], dict(self.data["stock_geometry"]["ext4"],
                                               linux_boot_areas=[4194304, 4194304]))

    def test_two_measured_boot_areas_and_both_returns(self):
        report = json.loads(REPORT.with_name("capacity-return.json").read_bytes())
        previous = json.loads(REPORT.with_name("dispatch-return.json").read_bytes())
        self.assertEqual(report["simulation"], "passed")
        self.assertIs(report["synthetic"], True)
        self.assertIs(report["host_selected"], True)
        for field in ("hardware_ready", "physical_boot_image_used", "physical_ownership_verified"):
            self.assertIs(report[field], False)
        self.assertEqual((report["host_resets"], report["verified_backup_bytes"]), (0, 0))
        self.assertEqual((report["temporary_boot"], report["recovery"]), ("unverified", "unverified"))
        self.assertEqual(report["reader_sha256"], previous["reader_sha256"])
        self.assertEqual(report["firmware"], "5.20.3")
        self.assertEqual(report["user_area_bytes"], 15758000128)
        self.assertEqual(report["saved_geometry"], dict(area_sectors=[8192] * 2, sector_bytes=512,
                         area_bytes=[4194304] * 2, read_only=[True, True], user_area_bytes=15758000128))
        self.assertEqual(report["linux_boot_areas"], report["saved_geometry"]["area_bytes"])
        self.assertEqual(report["control"], self.data["stock_geometry"]["ext4"])
        ref = previous["cases"]["ready"]
        for name in ("ready", "interrupted"):
            row = report[name]
            with self.subTest(name=name):
                self.assertEqual(row["stock"], report["control"])
                self.assertEqual(row["boot_model"], dict(boot_area_bytes=4194304, in_memory=True))
                self.assertEqual(row["loader_sha256"], ref["loader_sha256"])
                self.assertEqual(row["guest_resets"], 1)
                self.assertEqual(row["watchdog_events"], int(name == "interrupted"))
                self.assertEqual(row["timer"]["expirations"], row["watchdog_events"])
                self.assertEqual(row["timer"]["accepted"], int(name == "ready"))
                for field in ("guest_block_reads", "guest_block_writes", "msdc_mmio"):
                    self.assertEqual(row["io"][field], 0)
        ready, failed = report["ready"], report["interrupted"]
        self.assertEqual(ready["frames"], 14)
        self.assertEqual(ready["observed"], ref["observed"])
        self.assertEqual(failed["timer"]["budget_ns"], 480000000)
        self.assertEqual(failed["copied"]["phase"], "kernel")
        low, high = failed["copied"]["kernel"]
        self.assertTrue(0 < low <= high < previous["kernel_bytes"])
        for field in ("tree", "shelf"):
            self.assertEqual(failed["copied"][field], [0, 0])
        for field in ("completion_record_empty", "input_unchanged", "request_unanswered"):
            self.assertIs(failed[field], True)

    def test_runtime_watchdog_separates_frozen_and_sleeping_readers(self):
        run = json.loads(REPORT.with_name("live-watch.json").read_bytes())
        probes = json.loads(REPORT.with_name("live-mailbox.json").read_bytes())
        for report in (run, probes):
            self.assertEqual(report["simulation"], "passed")
            self.assertIs(report["synthetic"], True)
            self.assertIs(report["hardware_ready"], False)
        self.assertEqual(run["profile"], "sim-live-watch")
        self.assertEqual(run["firmware"], self.data["stock_geometry"]["firmware"])
        self.assertEqual(run["user_area_bytes"], USER_BYTES)
        self.assertEqual((run["host_resets"], run["verified_backup_bytes"]), (0, 0))
        self.assertEqual((run["recovery"], run["temporary_boot"]), ("unverified", "unverified"))
        self.assertIs(run["automatic_hardware_fallback_verified"], False)
        self.assertEqual((run["startup_budget_ns"], run["interval_ns"]), (4_000_000_000, 2_500_000_000))
        self.assertNotEqual(run["reader_sha256"], run["fixture_sha256"])
        previous = json.loads(REPORT.with_name("boot-watch.json").read_bytes())
        for digest in (run["reader_sha256"], run["fixture_sha256"]):
            self.assertRegex(digest, "^[0-9a-f]{64}$")
            self.assertNotIn(digest, (previous["reader_sha256"], previous["control_sha256"]))
        frames = {"prompt": 2, "reading": 6, "standby": 7, "healthy": 11}
        self.assertEqual(set(run["cases"]), set(frames))
        for case, row in run["cases"].items():
            with self.subTest(case=case):
                t, seen, io = row["timer"], row["observed"], row["io"]
                expired = int(case != "healthy")
                self.assertEqual(row["stock"], self.data["stock_geometry"]["ext4"])
                self.assertEqual(row["trial_sha256"], run["fixture_sha256" if expired else "reader_sha256"])
                self.assertEqual((row["frames"], row["guest_resets"], row["watchdog_events"]),
                                 (frames[case], 1, expired))
                self.assertEqual((t["arms"], t["acknowledgments"], t["expirations"]), (1, 1, expired))
                self.assertIs(t["pending_after_reset"], False)
                self.assertGreaterEqual(t["startup_ns"], run["startup_budget_ns"])
                self.assertGreaterEqual(t["last_check_ns"] - t["startup_ns"],
                                        (t["pulses"] + expired - 1) * run["interval_ns"])
                self.assertGreaterEqual(t["reset_ns"], t["last_check_ns"])
                self.assertGreater(t["stock_observed_ns"], run["interval_ns"])
                self.assertEqual((io["msdc_mmio"], io["guest_block_reads"], io["guest_block_writes"]),
                                 (0, 0, 0))
                if expired:
                    self.assertEqual(seen["samples"], 3)
                    self.assertGreater(seen["counter"], 0)
                    self.assertLess(seen["frozen_ns"], t["last_check_ns"])
                    self.assertIn(t["pulses"], (seen["accepted"], seen["accepted"] + 1))
                    if case == "prompt":
                        self.assertLess(seen["frozen_ns"], run["startup_budget_ns"])
                        self.assertEqual((seen["accepted"], t["pulses"]), (0, 1))
                    else:
                        self.assertGreaterEqual(seen["accepted"], 3)
                else:
                    self.assertTrue(118_000_000_000 <= seen["idle_ns"] <= 124_000_000_000)
                    self.assertGreaterEqual(seen["reading_checks"], 45)
                    self.assertGreaterEqual(seen["standby_checks"], 3)
                    self.assertGreaterEqual(t["pulses"], seen["reading_checks"] + seen["standby_checks"])
                    self.assertEqual((seen["page"], seen["bookmarks"]), (2, 1))
                    self.assertIs(seen["wake_same_frame"], True)
        self.assertEqual((probes["instances"], probes["attached_drives"], probes["repeated_expirations"]),
                         (269, 0, 0))
        self.assertEqual((probes["single_bit_errors_expired"], probes["runtime_bit_errors_expired"]), (128, 128))
        self.assertEqual(probes["retry_ns"], 1_000_000)
        for field in ("disabled_preserved_memory", "boot_only_preserved_pulse", "stale_cleared_on_start"):
            self.assertIs(probes[field], True)
        self.assertEqual(probes["cases"], {
            "no_ack": 0, "missing": 0, "zero": 0, "previous_attempt": 0, "stale": 1, "backwards": 1,
            "half_range": 1, "zero_after_wrap": 1, "wrong_nonce": 1, "skip_wrap": 5, "torn_completed": 2,
        })

    def test_progress_survives_two_automatic_returns_to_stock(self):
        report = json.loads(REPORT.with_name("save-return.json").read_bytes())
        self._check_progress(report, "sim-live-journal", {})

    def test_standby_preserves_the_same_bookmark_and_stock_result(self):
        report = json.loads(REPORT.with_name("power-return.json").read_bytes())
        prior = json.loads(REPORT.with_name("save-return.json").read_bytes())
        self._check_progress(report, "sim-live-power", dict(saved=14, torn=6, repair=6, reopen=14))
        self.assertIs(report["physical_charging_verified"], False)
        self.assertIs(report["physical_suspend_verified"], False)
        self.assertIsNone(report["battery_percentage"])
        self.assertEqual((report["cover_restores"], report["pmic_reads"], report["pmic_writes"],
                          report["frames"]), (20, 120, 0, 60))
        for name in ("reader", "fixture"):
            handoff = report["admission"][name]
            self.assertEqual(handoff["reader_sha256"], report[name + "_sha256"])
            self.assertIs(handoff["writable_image_unchanged"], True)
            self.assertEqual(handoff["mmio_events"], 0)
            self.assertEqual(len(handoff["rejected"]), 13)
            self.assertEqual(set(handoff["rejected"].values()), {7})
            self.assertIn("reserved_buffer", handoff["rejected"])
        png = {
            "alert": "6f32734f9342367837a8e76140f6215eada2a43c65827adbf248e00f3d78cb44",
            "charging": "4c0512be303acd0555ba17aa20219c2616a826222519b32b4b90dad1ec8229aa",
            "connected": "01683bf2dff43a31ee86dec5a5f46a4d4b936d22fcdd8254195438fd8c5856a4",
            "full": "85a345e0ce419efec6aa0d10a1adeeb2490c78c1c53035845e389f73474621e6",
            "sensor": "621d73deae0cda4539e068fbe8119b2d36a12b150665405188251ab00f095051",
            "unplugged": "01248e122121233e20a2ff7705363306387563ae80393071c0806d176e26ea49",
        }
        images = report["cases"]["saved"]["io"]["standby_sha256"]
        self.assertEqual(set(images), set(png))
        self.assertEqual(len(set(images.values())), 6)
        for name, digest in png.items():
            data = (REPORT.parent / "room" / ("power-" + name + ".png")).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
            self.assertRegex(images[name], "^[0-9a-f]{64}$")
        full = ["unplugged", "connected", "charging", "full", "alert", "sensor", "unplugged"]
        plans = dict(saved=full, torn=["unplugged", "sensor", "unplugged"],
                     repair=["unplugged", "alert", "unplugged"], reopen=full)
        for name, steps in plans.items():
            row = report["cases"][name]
            for key in ("marked_frame", "prior_sha256", "after_sha256"):
                self.assertEqual(row[key], prior["cases"][name][key])
            io = row["io"]
            count = len(steps)
            self.assertEqual((io["cover_restores"], io["pmic_samples"], io["pmic_reads"], io["pmic_rx_bytes"],
                              io["pmic_writes"]), (count, count, 6*count, 8*count, 0))
            self.assertEqual((io["pmic_tx"], io["pmic_rx"]), (0x47a02000, 0x47a02040))
            self.assertEqual(io["standby_sha256"], {k: images[k] for k in steps})
            self.assertEqual(io["input_history"], [int(k != "unplugged") for k in steps])
            self.assertEqual(io["thermistor_history"], [7 if k == "sensor" else 0 for k in steps])
            states = dict(charging=1, full=15, alert=16, sensor=1)
            self.assertEqual(io["charger_history"], [states.get(k, 0) for k in steps])
            if "charging" in steps:
                self.assertGreaterEqual(io["checks_while_charging"], 2)
            else:
                self.assertEqual(io["checks_while_charging"], 0)

    def test_read_only_session_has_no_media_and_returns_to_same_generation(self):
        trial = json.loads(REPORT.with_name("read-only.json").read_bytes())
        self.assertEqual(trial["simulation"], "passed")
        self.assertIs(trial["hardware_ready"], False)
        self.assertIs(trial["physical_recovery_verified"], False)
        for key in ("original_unchanged", "original_sync_refused", "wake_restored"):
            self.assertIs(trial[key], True)
        self.assertEqual((trial["restored_page"], trial["restored_bookmarks"], trial["cold_boots"]), (2, 1, 3))
        seed, snapshot, reopened = (trial[name] for name in ("seed", "snapshot", "reopened"))
        self.assertEqual((seed["writes"], seed["flushes"], seed["final_generation"]), (3, 3, 3))
        self.assertEqual(trial["generation"], seed["final_generation"])
        self.assertTrue(seed["abrupt_exit"])
        self.assertEqual((seed["screens"], snapshot["screens"], reopened["screens"]), (4, 12, 2))
        self.assertEqual((snapshot["disks"], reopened["disks"]), (0, 1))
        self.assertEqual(reopened["reader_sha256"], self.data["cold_progress"]["reader_sha256"])
        self.assertNotEqual(snapshot["reader_sha256"], reopened["reader_sha256"])
        self.assertEqual(set(snapshot["frames"]), {"home", "bookmarked", "removed", "next", "standby",
                                                   "controls", "daylight", "library", "second", "second-open"})
        self.assertEqual(set(reopened["frames"]), {"home", "bookmarked"})
        for result in (snapshot, reopened):
            self.assertEqual((result["journal_writes"], result["mmc_events"]), (0, 0))
            self.assertEqual(len(result["frames"]), len(set(result["frames"].values())))
            for digest in [result["reader_sha256"], *result["frames"].values()]:
                self.assertRegex(digest, r"^[a-f0-9]{64}$")
        self.assertNotEqual(snapshot["frames"]["bookmarked"], reopened["frames"]["bookmarked"])
        self.assertTrue(0 < trial["changed_caption_pixels"] <= 90 * 360)

    def test_changed_shelf_and_original_have_separate_progress(self):
        data = json.loads(REPORT.with_name("shelf-change.json").read_bytes())
        capacity = json.loads(REPORT.with_name("space-recovery.json").read_bytes())
        self.assertEqual(data["simulation"], "passed")
        self.assertIs(data["hardware_ready"], False)
        self.assertIs(data["physical_recovery_verified"], False)
        self.assertEqual(data["reader_sha256"], self.data["cold_progress"]["reader_sha256"])
        self.assertEqual((data["profile_bytes"], data["cold_boots"], data["mmc_events"]), (33280, 4, 0))
        self.assertEqual(data["summary"], dict(matched=1, new=1, omitted=1, saved=1, bookmarks=1,
                                               discarded_slots=0, light_settings=False, published=True))
        screens = data["panels"]
        self.assertEqual(set(screens), {"marked", "plain", "standby", "new-first", "removed"})
        self.assertEqual(screens["marked"], capacity["marked_sha256"])
        self.assertEqual(len(set(screens.values())), 5)
        for digest in screens.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        cases = data["cases"]
        expected = {
            "original": ([0, 0], [3, 2], [0, 1, 0, 2, 3], "old-first plain marked", "removed-first removed"),
            "changed": ([0, 3], [1, 4], [0, 3], "new-first", "marked standby marked plain"),
            "reopen": ([1, 4], [1, 4], [], "new-first", "plain"),
            "rollback": ([3, 2], [3, 2], [], "marked", "removed"),
        }
        self.assertEqual(set(cases), set(expected))
        for name, (initial, final, slots, first, second) in expected.items():
            case = cases[name]
            self.assertEqual(case["initial"], initial)
            self.assertEqual(case["final"], final)
            self.assertEqual(case["slots"], slots)
            self.assertEqual((case["reads"], case["writes"], case["flushes"]),
                             (4 + 4*len(slots), len(slots), len(slots)))
            self.assertEqual(case["frames"], [name + "-home", *first.split(), name + "-library",
                                              name + "-book", *second.split()])
            for key in ("before", "after"):
                self.assertRegex(case[key], r"^[0-9a-f]{64}$")
        self.assertEqual(len({cases[name][key] for name in ("original", "changed")
                              for key in ("before", "after")}), 4)
        for start, end in (("original", "rollback"), ("changed", "reopen")):
            self.assertEqual(cases[start]["after"], cases[end]["before"])
            self.assertEqual(cases[end]["before"], cases[end]["after"])

    def test_journal_capacity_and_repeated_interruptions(self):
        run = json.loads(REPORT.with_name("space-recovery.json").read_bytes())
        self.assertEqual(run["simulation"], "passed")
        self.assertIs(run["hardware_ready"], False)
        self.assertIs(run["physical_power_loss_verified"], False)
        self.assertEqual(run["mmc_events"], 0)
        self.assertEqual(run["reader_sha256"], self.data["diskless"]["sha256"])
        self.assertEqual(run["first_prefixes"], [64, 54])
        self.assertEqual(run["starts"], [0, 0, 0, 3, 3, 3, 3, 4, 4, 5])
        self.assertEqual((run["page"], run["bookmarks"], run["generation"]), (2, 1, 5))
        failures = run["failures"]
        self.assertEqual(set(failures), {"quota", "write", "prefix", "sync"})
        old, previous = run["before"]
        final, synced = run["after"]
        self.assertEqual(run["sync_retry"], [old, synced])
        other = dict(quota=None, write=previous, prefix=failures["prefix"]["other_sha256"], sync=synced)
        shown = failures["write"]["displayed_sha256"]
        warning = failures["write"]["warning_sha256"]
        distinct = {run["marked_sha256"], shown, warning, old, previous, final, synced, other["prefix"]}
        self.assertEqual(len(distinct), 8)
        for digest in distinct:
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        for stage, result in failures.items():
            with self.subTest(stage=stage):
                self.assertEqual(result["saved_sha256"], old)
                self.assertEqual(result["other_sha256"], other[stage])
                self.assertEqual(result["displayed_sha256"], shown)
                self.assertEqual(result["warning_sha256"], warning)
                self.assertIs(result["resumed"], True)
                self.assertIs(result["continued"], True)
                self.assertIs(result["acknowledged"], False)

    def test_early_ext4_recovery_and_late_control_share_their_overlays(self):
        report = json.loads(REPORT.with_name("remount-return.json").read_bytes())
        guest = json.loads(REPORT.with_name("guest-return.json").read_bytes())
        self.assertEqual(report["reader_sha256"], guest["reader_sha256"])
        self.assertEqual((report["simulation"], report["profile"], report["firmware"]),
                         ("passed", "sim-stock-return", "5.20.3"))
        self.assertIs(report["synthetic"], True)
        for field in ("hardware_ready", "physical_power_loss_verified", "transaction_replay_verified"):
            self.assertIs(report[field], False)
        self.assertEqual((report["recovery"], report["temporary_boot"]), ("unverified", "unverified"))
        self.assertEqual((report["user_area_bytes"], report["verified_backup_bytes"]), (USER_BYTES, 0))
        cases = report["cases"]
        self.assertEqual(set(cases), {"user_mount", "system_mount"})
        self.assertEqual(report["menu"], dict(init_link="/bin/recovery-util", prompt_in_initrd=True,
                                              requires_running_linux=True, independent_restore_verified=False))
        stock = self.data["stock_geometry"]["ext4"]
        for name, row in cases.items():
            with self.subTest(case=name):
                early = name == "user_mount"
                self.assertEqual(row["second"], stock)
                self.assertEqual(row["first"], dict(stock, dm0_mounted=not early, p8_read_after_entry=not early,
                                                    waveform_warning=not early))
                self.assertEqual(row["io"], guest["io"])
                self.assertEqual(row["boot_model"], dict(boot_area_bytes=4 << 20, in_memory=True))
                self.assertEqual((row["guest_resets"], row["host_resets"], row["frames"]), (1, 1, 14))
                for field in ("same_overlay", "same_header_across_reset", "initial_journal_clean",
                              "sample_block_unchanged"):
                    self.assertIs(row[field], True)
                self.assertEqual((row["host_inspection_reads"], row["host_inspection_bytes"]), (6, 24576))
                self.assertEqual(row["menu_after_init"], [True, True])
                self.assertEqual(row["recovery_flags"], [early, early, False])
                self.assertEqual(row["recovery_completed"], [False, early])
                self.assertEqual(row["journal_header_reads"], [1, 1])
                self.assertEqual(row["journal_header_writes"], [0, 3] if early else [3, 0])
                self.assertEqual(row["superblock_writes"], [1, 2] if early else [2, 2])
                self.assertEqual(row["write_bytes"], [4096, 36864] if early else [36864, 8192])
                self.assertIn(row["writes"], ([1, 8], [1, 9]) if early else ([8, 2], [9, 2]))

    def test_progress_unavailable_during_guest_return(self):
        report = json.loads(REPORT.with_name("save-loss.json").read_bytes())
        standby = json.loads(REPORT.with_name("standby-return.json").read_bytes())
        self.assertEqual(report["reader_sha256"], standby["reader_sha256"])
        self.assertEqual((report["profile"], report["firmware"]), ("sim-live-power", "5.20.3"))
        self.assertEqual((report["simulation"], report["recovery"], report["temporary_boot"]),
                         ("passed", "unverified", "unverified"))
        self.assertIs(report["synthetic"], True)
        self.assertIs(report["hardware_ready"], False)
        self.assertIs(report["physical_power_loss_verified"], False)
        self.assertIs(report["journal_unchanged"], True)
        self.assertEqual((report["host_resets"], report["verified_backup_bytes"]), (0, 0))
        self.assertEqual((report["initial_generation"], report["final_generation"], report["journal_bytes"]),
                         (3, 3, 33280))
        self.assertEqual((report["cold_launches"], report["frames"]), (5, 61))
        cases = report["cases"]
        plan = dict(absent=(12, 0, 0), unbound=(12, 0, 0), foreign=(12, 3, 0),
                    denied=(14, 4, 8), reopen=(11, None, 6))
        self.assertEqual(set(cases), set(plan))
        for name, (frames, probes, reads) in plan.items():
            with self.subTest(launch=name):
                row = cases[name]
                io = row["io"]
                self.assertEqual(row["stock"], self.data["stock_geometry"]["ext4"])
                self.assertEqual(row["boot_model"], dict(boot_area_bytes=4194304, in_memory=True))
                self.assertEqual(row["linux_boot_areas"], [4194304]*2)
                self.assertEqual((row["frames"], row["guest_resets"], row["watchdog_events"]), (frames, 1, 0))
                self.assertIs(row["armed_after_reset"], False)
                self.assertLessEqual(row["last_check_ns"], row["reset_ns"])
                self.assertGreater(row["stock_observed_ns"], 2500000000)
                self.assertGreaterEqual(io["checks_while_charging"], 2)
                self.assertGreaterEqual(row["checks"], io["checks_while_charging"])
                self.assertEqual((io["pmic_samples"], io["pmic_reads"], io["pmic_writes"]), (3, 18, 0))
                self.assertEqual(io["cover_restores"], 3)
                self.assertEqual(io["charger_history"], [0, 1, 0])
                self.assertEqual(io["input_history"], [0, 1, 0])
                self.assertEqual((io["msdc_mmio"], io["guest_block_reads"], io["guest_block_writes"]), (0, 0, 0))
                self.assertEqual(io["journal_header_reads"], int(name != "absent"))
                self.assertEqual(io.get("journal_identity_probes"), probes)
                self.assertEqual((io["journal_reads"], io["journal_writes"], io["journal_write_bytes"]),
                                 (reads, int(name == "denied"), 0))
                if name == "absent":
                    self.assertIsNone(row["journal"])
                else:
                    self.assertEqual(row["journal"], dict(available=False, reads=reads, writes=int(name == "denied"),
                                                          resets=2, flushes=0))
                self.assertRegex(row["page_sha256"], "^[a-f0-9]{64}$")
                self.assertRegex(row["dialog_sha256"], "^[a-f0-9]{64}$")
                self.assertEqual(row["dialog_sha256"] == cases["absent"]["dialog_sha256"], name != "reopen")
        self.assertEqual({cases[k]["page_sha256"] for k in ("absent", "unbound", "foreign")},
                         {cases["absent"]["page_sha256"]})
        self.assertEqual(len({row["page_sha256"] for row in cases.values()}), 3)
        self.assertEqual(cases["reopen"]["page_sha256"], standby["cases"]["reopen"]["marked_frame"])
        self.assertGreater(report["caption_pixels"], 0)
        self.assertGreater(report["prompt_pixels"], 0)
        for name, digest in (
                ("save-disabled", "19001f7737228fec30952ef706df6d1fd99930e52b32c1954638bae543636a4f"),
                ("unsaved-restart", "2ef1a1dcd3f1c5ca49a665fbf089408e9ffc612e2554d10cd1049cdaf58c9d84")):
            png = (REPORT.parent / "room" / (name + ".png")).read_bytes()
            self.assertEqual(hashlib.sha256(png).hexdigest(), digest)

    def test_cover_sensor_and_touch_stay_separate(self):
        route = json.loads(REPORT.with_name("lid-map.json").read_bytes())
        report = json.loads(REPORT.with_name("lid-trial.json").read_bytes())
        self.assertEqual(route["status"], "matched")
        self.assertEqual((route["hall"]["pin"], route["pin_controller"]["parent_intid"],
                          route["pmic"]["irq_pin"]), (14, 118, 62))
        self.assertTrue(route["probes"]["hall_probe_completed"])
        self.assertTrue(route["probes"]["pogo_reported_unavailable"])
        for key in ("hardware_ready", "wake_verified", "suspend_verified"):
            self.assertIs(route[key], False)
        self.assertIs(route["hall"]["closed_level_verified"], False)
        self.assertEqual((report["profile"], report["simulation"]), ("sim-lid", "passed"))
        self.assertEqual((report["recovery"], report["temporary_boot"]), ("unverified", "unverified"))
        self.assertIs(report["synthetic"], True)
        self.assertIs(report["hardware_ready"], False)
        self.assertIs(report["physical_wake_verified"], False)
        self.assertEqual(report["mmc_events"], 0)
        self.assertRegex(report["reader_sha256"], "^[a-f0-9]{64}$")
        self.assertEqual(report["route"]["gpio_writes"], 0)
        self.assertEqual(report["route"]["hall_interrupts"], 6)
        self.assertEqual(report["route"]["touch_reports"], 4)
        self.assertGreaterEqual(report["route"]["shared_waits"], 10)
        self.assertTrue(250000000 <= report["normal_ns"] < 1000000000)
        self.assertTrue(3000000000 <= report["recent_ns"] < 4000000000)
        self.assertEqual(report["admission"]["mmio_events"], 0)
        self.assertIs(report["admission"]["writable_image_unchanged"], True)
        self.assertEqual(list(report["admission"]["rejected"].values()), [7] * 10)
        home, page, sleep, first, cover, second, advance = report["frames"]
        self.assertEqual((first, cover, second), (page, sleep, page))
        self.assertEqual(len({home, page, sleep, advance}), 4)

    def test_noisy_key_standby(self):
        result = json.loads(REPORT.with_name("open-standby.json").read_bytes())
        closed = json.loads(REPORT.with_name("standby-return.json").read_bytes())
        before = json.loads(REPORT.with_name("power-return.json").read_bytes())
        self._check_progress(result, "sim-live-power", dict(saved=4, torn=5, repair=5, reopen=5))
        self.assertIs(result["physical_suspend_verified"], False)
        self.assertIs(result["physical_charging_verified"], False)
        self.assertIsNone(result["battery_percentage"])
        self.assertEqual((result["frames"], result["fallback_seconds"]), (39, 15))
        for case, mode in dict(saved="unplugged", torn="sensor", repair="alert", reopen="full").items():
            row = result["cases"][case]
            io = row["io"]
            count = 3 if case == "saved" else 4
            with self.subTest(case=case):
                self.assertEqual(row["linux_boot_areas"], [4194304] * 2)
                self.assertEqual(row["after_sha256"], before["cases"][case]["after_sha256"])
                self.assertEqual(io["preserved_frame"], closed["cases"][case]["io"]["preserved_frame"])
                self.assertEqual(io["key_restores"], 1)
                self.assertEqual(io["refreshes"], ["event", "timer", "event"][:count-1])
                self.assertEqual(set(io["standby_sha256"]), {"unplugged", "charging", mode})
                self.assertEqual((io["pmic_reads"], io["pmic_writes"]), (6 * count, 0))
                self.assertTrue(13e9 <= io["silent_change_ns"] <= 18e9)
                self.assertTrue(20 <= io["ignored_open_events"] <= 60)
                self.assertTrue(300e6 <= io["longest_gap_ns"] < 1e9)
                self.assertTrue(4 <= io["silent_change_checks"] <= row["checks"])

    def test_power_changes_during_a_single_closure(self):
        result = json.loads(REPORT.with_name("standby-return.json").read_bytes())
        previous = json.loads(REPORT.with_name("power-return.json").read_bytes())
        self._check_progress(result, "sim-live-power", dict(saved=9, torn=5, repair=6, reopen=10))
        self.assertIs(result["physical_suspend_verified"], False)
        self.assertIs(result["physical_charging_verified"], False)
        self.assertIsNone(result["battery_percentage"])
        self.assertEqual((result["pmic_samples"], result["pmic_reads"], result["pmic_writes"]), (30, 180, 0))
        self.assertEqual((result["event"], result["timer"], result["unchanged"]), (21, 1, 4))
        self.assertEqual((result["frames"], result["cover_restores"], result["fallback_seconds"]), (50, 4, 15))
        images = previous["cases"]["saved"]["io"]["standby_sha256"]
        labels = ("unplugged", "connected", "charging", "full", "alert", "sensor")
        for name, plan in dict(saved="012245230", torn="02250", repair="024430", reopen="0122452320").items():
            row = result["cases"][name]
            io = row["io"]
            before = previous["cases"][name]
            with self.subTest(case=name):
                for key in ("marked_frame", "prior_sha256", "after_sha256"):
                    self.assertEqual(row[key], before[key])
                self.assertEqual(row["boot_model"], dict(boot_area_bytes=4194304, in_memory=True))
                self.assertEqual(row["linux_boot_areas"], [4194304]*2)
                self.assertEqual(io["cover_restores"], 1)
                self.assertEqual(io["touch_transfers"], before["io"]["touch_transfers"] + 2)
                self.assertEqual(io["preserved_frame"] == row["marked_frame"], name != "torn")
                self.assertRegex(io["preserved_frame"], "^[0-9a-f]{64}$")
                self.assertEqual(io["pmic_reads"], 6 * len(plan))
                self.assertEqual(io["pmic_rx_bytes"], 8 * len(plan))
                self.assertEqual(io["pmic_writes"], 0)
                self.assertEqual(io["standby_sha256"], {labels[int(k)]: images[labels[int(k)]] for k in plan})
                self.assertEqual(io["input_history"], [int(k != "0") for k in plan])
                self.assertEqual(io["charger_history"], [(0, 0, 1, 15, 16, 1)[int(k)] for k in plan])
                self.assertEqual(io["thermistor_history"], [7 if k == "5" else 0 for k in plan])
                expected = ["unchanged" if a == b else "event" for a, b in zip(plan, plan[1:])]
                if name == "reopen":
                    expected[-1] = "timer"
                    self.assertTrue(13_000_000_000 <= io["silent_unplug_ns"] <= 18_000_000_000)
                    self.assertGreaterEqual(io["silent_unplug_checks"], 4)
                else:
                    self.assertEqual((io["silent_unplug_ns"], io["silent_unplug_checks"]), (0, 0))
                self.assertEqual(io["refreshes"], expected)

    def _check_progress(self, report, profile, extra):
        self.assertEqual(report["simulation"], "passed")
        self.assertEqual(report["profile"], profile)
        self.assertEqual(report["firmware"], self.data["stock_geometry"]["firmware"])
        self.assertEqual(report["user_area_bytes"], USER_BYTES)
        self.assertEqual((report["books"], report["journal_bytes"], report["cold_launches"]), (3, 33280, 4))
        self.assertIs(report["synthetic"], True)
        self.assertIs(report["hardware_ready"], False)
        self.assertIs(report["physical_power_loss_verified"], False)
        self.assertEqual((report["recovery"], report["temporary_boot"]), ("unverified", "unverified"))
        self.assertEqual((report["host_resets"], report["verified_backup_bytes"]), (0, 0))
        self.assertEqual((report["page"], report["bookmarks"]), (2, 1))
        self.assertNotEqual(report["reader_sha256"], report["fixture_sha256"])
        for digest in ("reader_sha256", "fixture_sha256"):
            self.assertRegex(report[digest], "^[0-9a-f]{64}$")
        expected = {
            "saved":  (0, 3, 4, 18, 3, 1536),
            "torn":   (3, 3, 4, 8, 1, 64),
            "repair": (3, 5, 7, 14, 2, 1024),
            "reopen": (5, 5, 5, 6, 0, 0),
        }
        cases = report["cases"]
        self.assertEqual(set(cases), set(expected))
        chain = [cases["saved"]["prior_sha256"]]
        frame = cases["saved"]["marked_frame"]
        self.assertRegex(frame, "^[a-f0-9]{64}$")
        for case, (before, after, frames, reads, writes, length) in expected.items():
            row = cases[case]
            io, disk = row["io"], row["journal"]
            auto = case in ("saved", "torn")
            with self.subTest(case=case):
                self.assertEqual(chain[-1], row["prior_sha256"])
                chain.append(row["after_sha256"])
                self.assertEqual(row["stock"], self.data["stock_geometry"]["ext4"])
                self.assertEqual(row["trial_sha256"], report["fixture_sha256" if auto else "reader_sha256"])
                self.assertEqual((row["initial_generation"], row["final_generation"]), (before, after))
                self.assertEqual((row["frames"], row["marked_frame"]), (frames + extra.get(case, 0), frame))
                self.assertEqual((row["guest_resets"], row["watchdog_events"]), (1, int(auto)))
                self.assertIs(row["armed_after_reset"], False)
                self.assertGreaterEqual(row["checks"], 2)
                self.assertLessEqual(row["last_check_ns"], row["reset_ns"])
                if auto:
                    self.assertEqual(row["freeze"]["samples"], 3)
                    self.assertLess(row["freeze"]["frozen_ns"], row["last_check_ns"])
                else:
                    self.assertIsNone(row["freeze"])
                self.assertEqual((disk["reads"], disk["writes"], disk["flushes"]), (reads, writes, writes))
                self.assertEqual(disk["resets"], 2)
                self.assertIs(disk["available"], False)
                self.assertEqual((io["journal_header_reads"], io["journal_reads"], io["journal_writes"],
                                  io["journal_write_bytes"]), (1, reads, writes, length))
                self.assertIs(io["journal_torn"], case == "torn")
                self.assertEqual((io["guest_block_reads"], io["guest_block_writes"], io["msdc_mmio"]),
                                 (0, 0, 0))
        self.assertEqual(len(set(chain[:-1])), 4)
        self.assertEqual(chain[-2], chain[-1])
        for digest in chain:
            self.assertRegex(digest, "^[0-9a-f]{64}$")

    def test_host_repair_matches_the_independent_stock_control(self):
        repaired = json.loads(REPORT.with_name("stock-repair.json").read_bytes())
        self.assertEqual(repaired["simulation"], "passed")
        self.assertIs(repaired["synthetic"], True)
        self.assertIs(repaired["host_rebuilt"], True)
        self.assertIs(repaired["hardware_ready"], False)
        self.assertEqual(repaired["recovery"], "unverified")
        self.assertEqual(repaired["temporary_boot"], "unverified")
        self.assertEqual(repaired["verified_backup_bytes"], 0)
        self.assertEqual(repaired["user_area_bytes"], USER_BYTES)
        self.assertEqual(repaired["saved_p1_bytes"], 13 << 20)
        self.assertEqual(repaired["fit_bytes"], self.data["stock_geometry"]["ext4"]["kernel_read_bytes"])
        self.assertIs(repaired["damaged_tail_rejected"], True)
        self.assertIs(repaired["original_removed_before_test"], True)
        self.assertIs(repaired["whole_readback_matched_before_boot"], True)
        self.assertEqual(repaired["failure"], dict(header_rejected=True, kernel_sector_reads=1,
                                                   guest_writes=0, linux_entry_observed=False,
                                                   user_mount_observed=False))
        self.assertEqual(repaired["restored"], self.data["stock_geometry"]["ext4"])

    def test_cable_safety_evidence_uses_one_reader(self):
        mapping = self.data["connector_map"]
        self.assertEqual((mapping["bus"], mapping["address"]), (0, 0x35))
        self.assertGreater(mapping["cdp_cycles"], 0)
        for key in ("wet_response_verified", "physical_current_verified", "enumeration_verified"):
            self.assertIs(mapping[key], False)
        trial = self.data["cable_trial"]
        admission = trial["admission"]
        self.assertEqual(admission["reader_sha256"], trial["reader_sha256"])
        self.assertNotEqual(trial["reader_sha256"], self.data["usb_live"]["kernel_sha256"])
        self.assertEqual(len(admission["rejected"]), 22)
        self.assertEqual(set(admission["rejected"].values()), {7})
        self.assertEqual(admission["mmio_events"], 0)
        self.assertIs(admission["writable_image_unchanged"], True)
        self.assertEqual(trial["packets_before_consent"], 0)
        self.assertEqual(trial["consent"]["denied"][-2:], ["detector_off", "port_mismatch"])
        self.assertIs(trial["busy"]["retry_disabled"], True)
        self.assertEqual(trial["busy"]["chunks"], 0)
        counts = {"consent": 4, "replacement": 2, "link_down": 2, "power_loss": 2, "busy": 1}
        for name, count in counts.items():
            with self.subTest(name=name):
                row = trial[name]
                trace = row["i2c"]
                self.assertEqual(trace["samples"], count)
                self.assertEqual(trace["detector_reads"], count * 2)
                self.assertEqual(trace["detector_rx_bytes"], count * 6)
                self.assertEqual((trace["data_writes"], trace["latch_reads"]), (0, 0))
                self.assertEqual((row["original_page"], row["original_marks"]), (2, 1))
                self.assertIs(row["original_unchanged"], True)
                self.assertEqual(row["books"], 3 if name == "consent" else 1)
                self.assertIs(row["new_book_open"], name == "consent")


if __name__ == "__main__":
    unittest.main()
