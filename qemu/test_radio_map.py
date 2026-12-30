"""Offline checks for the PW7 connectivity resource inventory."""
from io import StringIO
import unittest
from unittest.mock import patch

from . import radio_map as radio
from . import readiness_hw


class RadioMap(unittest.TestCase):
    def test_captures(self):
        live = radio.check(radio.capture("live"))
        self.assertEqual(live, radio.check(radio.capture("stock")))
        self.assertEqual(live["btif"]["tx_dma"], 0x11000480)
        self.assertEqual(live["btif"]["rx_dma"], 0x11000500)
        self.assertFalse(live["hardware_tested"])

    def test_resources(self):
        for node, field, value in (
            (radio.BT, "index", "2"),
            (radio.BT, "node_irq_cells", "0 39 8"),
            (radio.SHARED, "size", "1"),
            (radio.WIFI, "start", "0"),
            (radio.SDIO, "status", "okay"),
            (radio.RESERVED, "kind", "mmio"),
        ):
            with self.subTest(node=node, field=field):
                rows = radio.capture("live")
                next(r for r in rows if r["node"] == node and r["index"] == "0")[field] = value
                with self.assertRaises(ValueError):
                    radio.check(rows)

    def test_swapped_dma(self):
        rows = radio.capture("live")
        for row in rows:
            if row["node"] == radio.BT and row["index"] in ("1", "2"):
                row["index"] = "2" if row["index"] == "1" else "1"
        with self.assertRaisesRegex(ValueError, "Resource mismatch"):
            radio.check(rows)
        with patch.object(radio, "capture", side_effect=[radio.capture("stock"), rows]):
            inventory = radio.saved_inventory()
        self.assertEqual(inventory["csv"], {"stock": "matched", "live": "invalid"})
        self.assertIsNone(inventory["profile"])
        self.assertFalse(inventory["hardware_ready"])

    def test_dma_interrupt_order(self):
        rows = radio.capture("stock")
        for row in rows:
            if row["node"] == radio.BT:
                row["node_irq_cells"] = "0 39 8 0 36 8 0 35 8"
        with self.assertRaisesRegex(ValueError, "Resource mismatch"):
            radio.check(rows)

    def test_readiness_separates_saved_csv_from_supplied_dtb(self):
        with patch.object(readiness_hw.Path, "exists", return_value=False):
            result = readiness_hw.report()
        self.assertEqual(result["capture"], "missing")
        self.assertFalse(result["checks"]["wifi"]["captured"])
        self.assertFalse(result["ready"])
        inventory = result["saved_radio_inventory"]
        self.assertEqual(inventory["csv"], {"stock": "matched", "live": "matched"})
        self.assertEqual(inventory["profile"], radio.check(radio.capture("live")))
        self.assertFalse(inventory["hardware_ready"])

    def test_no_profile_for_unavailable_or_corrupt_files(self):
        with patch.object(radio, "capture", side_effect=[OSError("private-path"), [{}]]):
            inventory = radio.saved_inventory()
        self.assertEqual(inventory["csv"], {"stock": "unavailable", "live": "invalid"})
        self.assertNotIn("private-path", str(inventory))
        self.assertIsNone(inventory["profile"])

    def test_malformed_csv(self):
        for text in ("node,index,index\n", "node,index\nshort\n", "node,index\na,1,2\n"):
            with self.subTest(text=text), patch.object(radio.Path, "open", return_value=StringIO(text)):
                with self.assertRaises(ValueError):
                    radio.capture("live")

    def test_missing_or_duplicate(self):
        rows = radio.capture("stock")
        reserve = next(r for r in rows if r["node"] == radio.RESERVED)
        for altered in (rows + [reserve], [r for r in rows if r != reserve]):
            with self.assertRaises(ValueError):
                radio.check(altered)

    def test_guest_ram_overlap(self):
        for bank in ((0x5EFFFFFF, 0x5F000001), (0x5F3FFFFF, 0x60000000)):
            with self.assertRaisesRegex(ValueError, "reservation"):
                radio.check(radio.capture("live"), banks=[bank])
