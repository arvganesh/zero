"""Check interrupted-copy inference on synthetic bytes without any emulator."""
import itertools
import unittest

from . import flight_copy


FILL = b"\xa5"
K, T, S = 3 << 20, 512 << 10, 16 << 20
KERNEL = bytes(K)


def windows(kernel=KERNEL, tree=b"T" * 40, shelf=b"S"):
    return ((0x46000000, kernel, K), (0x44000000, tree, T), (0x48000000, shelf, S))


def snapshot(parts, counts):
    return tuple((data[:n] + FILL * (len(data) - n)).ljust(size, b"\0")
                 for (_, data, size), n in zip(parts, counts))


class Bounds(unittest.TestCase):
    def test_against_all_possible_stores(self):
        # An independent oracle enumerates each actual ARM store boundary,
        # grouping cuts which produce exactly the same bytes.
        for size in range(1, 12):
            for values in itertools.product((0, 0xa5), repeat=size):
                data = bytes(values)
                by_result = {}
                for count in range(size + 1):
                    if count % 4 == 0 or size - count < size % 4:
                        state = data[:count] + FILL * (size - count)
                        by_result.setdefault(state, []).append(count)
                for state, cuts in by_result.items():
                    self.assertEqual(flight_copy._bounds(data, state), (min(cuts), max(cuts)))

    def test_all_corrupt_patterns_in_two_words_and_tail(self):
        data = b"123456789"
        for mask in itertools.product((False, True), repeat=len(data)):
            state = bytes(byte if bit else 0xa5 for byte, bit in zip(data, mask))
            if sum(mask) in (0, 4, 8, 9) and mask == tuple(sorted(mask, reverse=True)):
                self.assertEqual(flight_copy._bounds(data, state), (sum(mask), sum(mask)))
            else:
                with self.assertRaises(ValueError):
                    flight_copy._bounds(data, state)


class Observation(unittest.TestCase):
    def test_minimum_and_exact_boundaries(self):
        parts = windows()
        for counts, phase in (((0, 0, 0), "before"), ((4, 0, 0), "kernel"),
                              ((K, 0, 0), "ambiguous"), ((K, 4, 0), "tree"),
                              ((K, 40, 0), "ambiguous"), ((K, 40, 1), "complete")):
            with self.subTest(counts=counts):
                kernel, tree, shelf = counts
                self.assertEqual(flight_copy.observe(parts, snapshot(parts, counts)),
                                 dict(kernel=[kernel]*2, tree=[tree]*2, shelf=[shelf]*2, phase=phase))

    def test_maximum(self):
        parts = windows(tree=b"T" * T, shelf=b"S" * S)
        self.assertEqual(flight_copy.observe(parts, snapshot(parts, (K, T, S))),
                         dict(kernel=[K, K], tree=[T, T], shelf=[S, S], phase="complete"))

    def test_word_ambiguity_and_byte_tail(self):
        parts = windows(tree=b"T"*40 + FILL*4 + b"abcd" + FILL + b"ef", shelf=b"S"*4 + FILL + b"gh")
        for counts, expected in (
                ((K, 40, 0), dict(tree=[40, 44], shelf=[0, 0], phase="tree")),
                ((K, 48, 0), dict(tree=[48, 49], shelf=[0, 0], phase="tree")),
                ((K, 50, 0), dict(tree=[50, 50], shelf=[0, 0], phase="tree")),
                ((K, 51, 4), dict(tree=[51, 51], shelf=[4, 5], phase="shelf")),
                ((K, 51, 6), dict(tree=[51, 51], shelf=[6, 6], phase="shelf"))):
            with self.subTest(counts=counts):
                self.assertEqual(flight_copy.observe(parts, snapshot(parts, counts)),
                                 dict(kernel=[K, K], **expected))

    def test_uncertainty_across_slots(self):
        parts = windows(kernel=KERNEL[:-4] + FILL*4, tree=FILL*40, shelf=FILL*4 + b"abcd")
        for counts, expected in (
                ((0, 0, 0), dict(kernel=[0, 0], tree=[0, 0], shelf=[0, 0], phase="before")),
                ((K, 40, 0), dict(kernel=[K-4, K], tree=[0, 40], shelf=[0, 4], phase="ambiguous")),
                ((K, 40, 8), dict(kernel=[K, K], tree=[40, 40], shelf=[8, 8], phase="complete"))):
            with self.subTest(counts=counts):
                self.assertEqual(flight_copy.observe(parts, snapshot(parts, counts)), expected)
        parts = windows(kernel=FILL*K, tree=FILL*40, shelf=FILL)
        self.assertEqual(flight_copy.observe(parts, snapshot(parts, (K, 40, 1))),
                         dict(kernel=[0, K], tree=[0, 40], shelf=[0, 1], phase="ambiguous"))

    def test_reject_gaps_wrong_bytes_split_words_and_nonzero_padding(self):
        parts = windows()
        for counts in ((K-4, 4, 0), (K, 36, 1), (0, 0, 1), (K-1, 0, 0), (K, 39, 0)):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                flight_copy.observe(parts, snapshot(parts, counts))
        intact = snapshot(parts, (K, 40, 1))
        for slot, offset in ((0, 0), (0, K-1), (1, 39), (1, 40), (1, T-1), (2, 0), (2, 1), (2, S-1)):
            changed = list(intact)
            data = changed[slot]
            changed[slot] = data[:offset] + b"!" + data[offset+1:]
            with self.subTest(slot=slot, offset=offset), self.assertRaises(ValueError):
                flight_copy.observe(parts, tuple(changed))

    def test_reject_changed_shapes_addresses_and_lengths(self):
        parts = windows()
        intact = snapshot(parts, (0, 0, 0))
        for wrong in (parts[:2], parts[::-1], parts*2, ((), *parts[1:]),
                      ((0x46000004, KERNEL, K), *parts[1:]),
                      ((0x46000000, KERNEL, K-1), *parts[1:]),
                      windows(kernel=KERNEL[:-1]), windows(tree=bytes(39)),
                      windows(tree=bytes(T+1)), windows(shelf=b""), windows(shelf=bytes(S+1))):
            with self.assertRaises(ValueError):
                flight_copy.observe(wrong, intact)
        for wrong in (intact[:2], intact[::-1], intact*2, (None, *intact[1:]),
                      (intact[0][:-1], *intact[1:]), (*intact[:2], b"S")):
            with self.assertRaises(ValueError):
                flight_copy.observe(parts, wrong)


if __name__ == "__main__":
    unittest.main()
