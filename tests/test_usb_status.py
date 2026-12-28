import unittest

from unittest.mock import patch

from usb_status import describe, watch


class USBStatus(unittest.TestCase):
    sample = '''+-o MTP@0
      "idVendor" = 0x1949
      "idProduct" = 0x9981
      "USB Product Name" = "Kindle Paperwhite"
      "USB Serial Number" = "PRIVATE"
      "kUSBString" = "MTP"
'''

    def test_only_public_values(self):
        self.assertEqual(describe(self.sample), ["Kindle Paperwhite · 1949:9981 · MTP"])
        private = self.sample.replace("Paperwhite", "PRIVATE")
        self.assertEqual(describe(private), ["Amazon USB device · 1949:9981 · MTP"])

    def test_watch_reconnection_and_privacy(self):
        original = self.sample.replace("MTP@0", "MTP@0 <class IOUSBHostInterface, id 0x9876, active>")
        replaced = original.replace("0x9876", "0x5432")
        updates = [original, original, replaced, OSError(), OSError(), "", "", original, KeyboardInterrupt]
        with patch("usb_status.read_registry", side_effect=updates), patch("usb_status.time.sleep"), \
                patch("builtins.print") as output:
            with self.assertRaises(KeyboardInterrupt):
                watch()
        labels = [c.args[1] for c in output.call_args_list]
        self.assertEqual(len(labels), 5)
        self.assertEqual(labels[0], labels[-1])
        self.assertIn("registry entry changed", labels[1])
        self.assertIn("connection unknown", labels[2])
        self.assertIn("No matching", labels[3])
        for private in ("PRIVATE", "0x9876", "0x5432"):
            self.assertNotIn(private, str(output.call_args_list))

    def test_scope_interfaces_independently(self):
        other_vendor = self.sample.replace("0x1949", "0x1234")
        other_product = self.sample.replace("0x9981", "0x9999")
        no_label = self.sample.replace('"MTP"', '"PRIVATE"')
        self.assertEqual(describe(other_vendor + other_product), [])
        self.assertEqual(describe(other_vendor + no_label),
                         ["Kindle Paperwhite · 1949:9981 · unconfirmed interface"])


if __name__ == "__main__":
    unittest.main()
