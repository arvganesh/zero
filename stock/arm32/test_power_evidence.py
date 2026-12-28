"""Offline tests for recorded charger data. No PW7 connection required."""
import unittest
from stock.arm32.power_evidence import intervals


class Evidence(unittest.TestCase):
    def test_limits_and_presence_are_not_battery_current(self):
        readings = list(intervals([
            "[1.0] charger_hal_charger_update_status: Charger online: 1, current_limit: 3000.",
            "[2.0] bd71827-power gauge: soc_rpt:98 curr:331668, vbat:4457000",
            "[3.0] charger_hal_charger_update_status: Charger online: 1, current_limit: 500.",
            "[4.0] bd71827-power gauge: soc_rpt:100 curr:-999, vbat:4400000",
            "[5.0] charger_hal_charger_update_status: Charger online: 0, current_limit: 500.",
        ]))
        self.assertEqual(len(readings), 2)
        self.assertEqual(readings[0].readings, [(98, 331668), (100, -999)])
        self.assertIn("no gauge samples", readings[1].summary())

    def test_unknown_or_invalid_supply(self):
        items = list(intervals([
            "[1.0] bd71827-power gauge: soc_rpt:98 curr:-500,",
            "[2.0] charger_hal_charger_update_status: Charger online: 0,",
            "[3.0] bd71827-power gauge: soc_rpt:1900 curr:333,",
            "[0.2] bd71827-power gauge: soc_rpt:99 curr:333,",
        ]))
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0].readings)
