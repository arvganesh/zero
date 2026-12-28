"""Generated journal-loss traces with a real guest-reset and stock trace grammar."""
import unittest

from . import cold_trial, power_trace, save_trace
from . import test_power_trace as power
from . import test_save_trace as saved

MAGIC = saved.reg(0, 0x314d564e)
WORD = saved.reg(32, 0x03020100)
FOREIGN = (MAGIC + WORD) * 3
HEADER = saved.block(0)
READS = (saved.pair(saved.THREE, saved.TWO) + saved.pair(index=2)
         + saved.pair(index=4) + saved.pair(saved.THREE, saved.TWO))
DENIED = saved.write(1, saved.FOUR, True).replace(saved.block(1024, 64, True), b"")
EVENTS = {"absent": b"", "unbound": b"", "foreign": FOREIGN, "denied": READS + DENIED}


def plan(loss):
    denied = loss == "denied"
    return dict(loss=loss, watchdog=False, initial=None if loss == "absent" else saved.INPUT,
                ops=cold_trial._ops(3, [4], "fail") if denied else [],
                writes=[saved.FOUR] if denied else [])


def trace(loss, *, combined=False):
    events = EVENTS[loss]
    if combined:
        raw = power.RAW.replace(saved.FIRST, events).replace(saved.EXPIRED, saved.RESET)
    else:
        raw = saved.trace(events, reset=saved.RESET)
    return raw.replace(HEADER, b"", 1) if loss == "absent" else raw


class LossTrace(unittest.TestCase):
    def test_independent_and_combined(self):
        for loss, probes, reads, writes in (("absent", 0, 0, 0), ("unbound", 0, 0, 0),
                                           ("foreign", 3, 0, 0), ("denied", 4, 8, 1)):
            for combined in (False, True):
                with self.subTest(loss=loss, combined=combined):
                    raw = trace(loss, combined=combined)
                    if combined:
                        io, boot = power_trace.validate(raw, 1, external=power.INPUT, **plan(loss))
                        self.assertEqual((io["pmic_samples"], io["touch_transfers"]), (3, 4))
                    else:
                        io, boot = save_trace.validate(raw, 1, **plan(loss))
                    self.assertEqual(io["journal_header_reads"], int(loss != "absent"))
                    self.assertEqual(io["journal_identity_probes"], probes)
                    self.assertEqual((io["journal_reads"], io["journal_writes"]), (reads, writes))
                    self.assertEqual(io["journal_write_bytes"], 0)
                    self.assertIs(io["journal_torn"], False)
                    self.assertEqual((io["guest_block_reads"], io["guest_block_writes"], io["msdc_mmio"]),
                                     (0, 0, 0))
                    self.assertEqual(boot["overlay_write_partitions"], [10])

    def test_separate_from_normal_launch(self):
        normal = save_trace.validate(saved.RAW, 1, **saved.PLAN)
        self.assertNotIn("journal_identity_probes", normal[0])
        self.assertEqual(normal, save_trace.validate(saved.RAW, 1, loss=None, **saved.PLAN))
        for loss in EVENTS:
            for wrong in EVENTS:
                if loss != wrong:
                    with self.subTest(loss=loss, wrong=wrong), self.assertRaises(RuntimeError):
                        save_trace.validate(trace(wrong), 1, **plan(loss))

    def test_header_and_storage_boundaries(self):
        for loss in EVENTS:
            raw = trace(loss)
            for event in (HEADER, saved.block(512), saved.block(512, 512, True), MAGIC,
                          saved.reg(0, 0).replace(b"amaro-journal", b"unassigned"), saved.CARD):
                with self.subTest(loss=loss, event=event), self.assertRaises(RuntimeError):
                    save_trace.validate(raw.replace(saved.START, saved.START + event), 1, **plan(loss))
            for bad in (raw.replace(saved.RESET, saved.EXPIRED), raw.replace(saved.RESET, saved.RESET * 2),
                        raw.replace(saved.RESET, saved.RESET + WORD), raw.replace(saved.FRAME, b""),
                        raw.replace(saved.LINUX, b""), raw.replace(saved.START, HEADER + saved.START),
                        raw[:-1]):
                with self.subTest(loss=loss), self.assertRaises(RuntimeError):
                    save_trace.validate(bad, 1, **plan(loss))
            if loss != "absent":
                for bad in (raw.replace(HEADER, b""), raw.replace(HEADER, saved.block(0, 64)),
                            raw.replace(b"blk 0x1", b"blk 0x3"), raw.replace(b"bs 0x5", b"bs 0x4")):
                    with self.subTest(loss=loss), self.assertRaises(RuntimeError):
                        save_trace.validate(bad, 1, **plan(loss))

    def test_foreign_stops_after_first_word_of_each_identity(self):
        raw = trace("foreign")
        for event in (b"", WORD * 2, WORD + saved.reg(36, 0x07060504), saved.reg(32, 0),
                      saved.reg(32, 0x03020100, True), saved.reg(36, 0x03020100),
                      WORD.replace(b"cpu 0", b"cpu 1"), WORD.replace(b"mr 0xd", b"mr 0xf"),
                      WORD.replace(b"size 4", b"size 2"), WORD + saved.reg(4, 0, True)):
            with self.subTest(event=event), self.assertRaises(RuntimeError):
                save_trace.validate(raw.replace(WORD, event, 1), 1, **plan("foreign"))
        signed = 0xffffffff80000000
        initial = saved.INPUT[:8] + b"\0\0\0\x80" + saved.INPUT[12:]
        signed_raw = raw.replace(WORD, saved.reg(32, signed))
        io, _ = save_trace.validate(signed_raw, 1, **(plan("foreign") | dict(initial=initial)))
        self.assertEqual(io["journal_identity_probes"], 3)

    def test_denial_requires_exact_payload_and_failed_status_without_backend_write(self):
        raw = trace("denied")
        status = saved.reg(12, 2)
        for end in (b"", DENIED.replace(status, b""), DENIED.replace(status, saved.reg(12, 1)),
                    DENIED.replace(saved.reg(8, 2, True), b""),
                    DENIED.replace(saved.reg(512 + 8, 4, True), saved.reg(512 + 8, 2, True)),
                    DENIED + saved.pair(saved.THREE, saved.TWO), saved.write(1, saved.FOUR),
                    saved.write(1, saved.FOUR, True), DENIED.replace(status, saved.block(1024, 512, True) + status)):
            with self.subTest(length=len(end)), self.assertRaises(RuntimeError):
                save_trace.validate(raw.replace(DENIED, end), 1, **plan("denied"))

    def test_invalid_loss_plans(self):
        for loss in EVENTS:
            expected = plan(loss)
            for change in (dict(watchdog=True), dict(loss="other"), dict(initial=b""), dict(ops=None),
                           dict(writes=None), dict(ops=[(0, 1)]), dict(writes=[saved.TWO])):
                with self.subTest(loss=loss, key=list(change)), self.assertRaises(ValueError):
                    save_trace.validate(trace(loss), 1, **(expected | change))
        for change in (dict(ops=cold_trial._ops(2, [4], "fail")), dict(writes=[]),
                       dict(ops=cold_trial._ops(3, [4], None)), dict(writes=[saved.FOUR[:-1]])):
            with self.assertRaises(ValueError):
                save_trace.validate(trace("denied"), 1, **(plan("denied") | change))
        with self.assertRaises(ValueError):
            save_trace.validate(trace("absent"), 1, **(plan("absent") | dict(initial=saved.INITIAL)))


if __name__ == "__main__":
    unittest.main()
