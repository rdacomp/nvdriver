#!/usr/bin/env python3
"""Host tests for tools/gsp_log_decode.py's LibOS2 record split."""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gsp_log_decode as g  # noqa: E402

SITE = 0x600_0000  # a metadata VA (LibOS2 writes it bare)


def ring(cap, qwords):
    """A ring of `cap` slots holding `qwords` from absolute index 0, `put` after the last."""
    slots = [0] * cap
    for i, v in enumerate(qwords):
        slots[i % cap] = v
    return struct.pack(f"<Q{cap}Q", len(qwords), *slots)


class LibOS2Split(unittest.TestCase):
    def test_first_record_of_a_loss_free_ring(self):
        self.assertEqual(g.records(ring(16, [SITE, 1_000])), [(1_000, 0, SITE, [])])
        self.assertEqual(len(g.records(ring(16, [7, SITE, 1_000, SITE + 8, 2_000]))), 2)

    def test_lost_qwords_leave_the_start_unknown(self):
        self.assertEqual(g.records(ring(16, [SITE, 1_000]), lost=4), [])

    def test_hour_long_gap_between_records(self):
        hour = 3_600_000_000_000
        recs = g.records(ring(16, [SITE, 1_000, SITE + 8, 1_000 + 2 * hour]))
        self.assertEqual([r[0] for r in recs], [1_000, 1_000 + 2 * hour])


class LibOS3Walk(unittest.TestCase):
    def test_slots_refilled_after_put_was_read_end_the_walk(self):
        meta = 3 << 56 | 2 << 48 | 0x1000  # task 3, 2 qwords (no arguments)
        qwords = [v for ts in (10, 20, 30, 40) for v in (meta, ts)]
        data = bytearray(ring(8, qwords))
        struct.pack_into("<QQ", data, 8, meta, 50)  # a newer record lands in the oldest slots mid-capture
        self.assertEqual([r[0] for r in g.records(bytes(data))], [20, 30, 40])


class RefilledBelowPoison(unittest.TestCase):
    def test_a_refilled_record_below_a_poison_gap_ends_the_walk(self):
        poison = g.LOG_LOST_POISON
        for meta, want in ((SITE, [40]), (3 << 56 | 2 << 48 | 0x1000, [30, 40])):
            with self.subTest(meta=hex(meta)):
                # the record at qwords 2-3 was refilled with one newer than those above the gap
                recs = g.records(ring(16, [meta, 10, meta, 99, poison, poison, meta, 30, meta, 40]), lost=2)
                self.assertEqual([r[0] for r in recs], want)


class StreamLayout(unittest.TestCase):
    def test_truncated_ring_is_rejected(self):
        payload = ring(8, [v for ts in (10, 20, 30, 40, 50) for v in (SITE, ts)])
        hdr = b"LOGRM\0\0\0" + struct.pack("<QQ", len(payload), 0)
        truncated = hdr + payload[: 8 + 6 * 8]  # put plus six of eight slots
        with self.assertRaises(g.TruncatedRing):
            list(g.rings(truncated))
        recs = g.records(ring(16, [SITE, 10, SITE, 20]))
        self.assertEqual([r[0] for r in recs], [10, 20])


class LibOS2CaptureRaces(unittest.TestCase):
    def test_refilled_oldest_slots_are_an_overwritten_boundary(self):
        qwords = [v for ts in (10, 20, 30, 40) for v in (SITE, ts)]
        data = bytearray(ring(8, qwords))
        struct.pack_into("<QQ", data, 8, SITE, 50)
        # LibOS2 needs the previous pair; the refilled SITE/50 is newer than timestamp 20, so that record
        # is dropped with the overwritten edge. 30 and 40 still decode.
        self.assertEqual([r[0] for r in g.records(bytes(data))], [30, 40])

    def test_poison_gap_is_not_read_as_zero_arguments(self):
        poison = g.LOG_LOST_POISON
        recs = g.records(ring(16, [SITE, 5, SITE, 10, poison, poison, SITE, 30]), lost=2)
        self.assertEqual([(r[0], r[3]) for r in recs], [(10, [])])
        self.assertFalse(any(r[0] == 30 for r in recs))

    def test_legitimate_zero_arguments_survive(self):
        recs = g.records(ring(16, [SITE, 10, 0, 0, SITE, 30]))
        self.assertEqual([(r[0], r[3]) for r in recs], [(10, []), (30, [0, 0])])


class LibOS3Poison(unittest.TestCase):
    def packed(self, nargs, site=0x1000):
        return 3 << 56 | nargs << 48 | site

    def test_poison_inside_packed_arguments_is_rejected(self):
        poison = g.LOG_LOST_POISON
        meta = self.packed(4)
        recs = g.records(ring(16, [poison, 7, meta, 30]), lost=1)
        self.assertEqual(recs, [])

    def test_packed_records_below_a_poison_gap_still_decode(self):
        poison = g.LOG_LOST_POISON
        older = self.packed(2)
        newer = self.packed(4)
        recs = g.records(ring(16, [older, 10, poison, 7, newer, 30]), lost=2)
        self.assertEqual([r[0] for r in recs], [10])
        self.assertEqual(recs[0][3], [])

    def test_poisoned_tail_does_not_hide_packed_records(self):
        poison = g.LOG_LOST_POISON
        meta = self.packed(2)
        recs = g.records(ring(16, [meta, 10, meta, 20, poison, poison]), lost=2)
        self.assertEqual([r[0] for r in recs], [10, 20])

    def test_packed_zero_arguments_survive(self):
        meta = self.packed(4)
        recs = g.records(ring(16, [0, 0, meta, 30]))
        self.assertEqual([(r[0], r[3]) for r in recs], [(30, [0, 0])])


if __name__ == "__main__":
    unittest.main()
