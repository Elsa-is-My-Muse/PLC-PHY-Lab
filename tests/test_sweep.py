from __future__ import annotations
import unittest
import numpy as np
from tools.sweep_data import SweepAssembler, parse_row


def row(low, high, value=0, stamp='15:22:21.000001'):
    # Ten displayed bins, FFT size 40; widths are in the actual CSV units.
    return parse_row(f'2026-11-30, {stamp}, {low}, {high}, {(high-low)/10:.2f}, 40, '+','.join([str(value)]*10))


class SweepTests(unittest.TestCase):
    def test_interleaved_chunks_sort_and_clip_requested_band(self):
        a = SweepAssembler(2e6,30e6)
        for lo in [2,12,7,17,22,32,27,37]:
            self.assertIsNone(a.add(row(lo*1e6,(lo+5)*1e6,lo)))
        out=a.add(row(2e6,7e6,99,'15:22:21.000002'))
        self.assertEqual(a.complete,1)
        self.assertEqual(a.actual_high_hz,42e6)
        f=out['frequencies_hz']
        self.assertTrue(np.all(np.diff(f)>0))
        self.assertGreaterEqual(f.min(),2e6)
        self.assertLess(f.max(),30e6)
        self.assertEqual(len(f),56)
        np.testing.assert_array_equal(out['power_db'][:10],2)
        self.assertIsNone(a.finish())  # incomplete second sweep is not merged with the first
        self.assertEqual(a.incomplete,1)

    def test_repeated_host_timestamp_does_not_collapse_distinct_sweeps(self):
        a=SweepAssembler(2e6,12e6)
        a.add(row(2e6,7e6,1))
        a.add(row(7e6,12e6,2))
        first=a.add(row(2e6,7e6,3))
        self.assertIsNotNone(first)
        a.add(row(7e6,12e6,4))
        second=a.finish()
        self.assertEqual(a.complete,2)
        self.assertEqual(a.duplicate_rows,0)
        self.assertEqual(first['power_db'][0],1)
        self.assertEqual(second['power_db'][0],3)

    def test_missing_frequency_segment_is_not_filled_from_older_sweep(self):
        a=SweepAssembler(2e6,17e6)
        for lo in [2,12]:a.add(row(lo*1e6,(lo+5)*1e6))
        self.assertIsNone(a.finish())
        self.assertEqual(a.incomplete,1)
        self.assertEqual(a.complete,0)

    def test_partial_final_frequency_chunk_is_accepted(self):
        a=SweepAssembler(2e6,9e6)
        for lo in [2,7]:a.add(row(lo*1e6,(lo+5)*1e6))
        self.assertEqual(len(a.finish()['power_db']),14)
        self.assertIsNone(a.finish())

    def test_malformed_nonfinite_or_mismatched_csv_is_rejected(self):
        for text in ('short row','2026-11-30, 0, 2, 7, 1, 4, nan',
                     '2026-11-30, 0, 2, 7, 1, 8, 2',
                     '2026-11-30, 0, 7, 2, 5, 4, 1',
                     '2026-11-30, 0, 2, 7, 5, 4, invalid'):
            with self.subTest(text=text),self.assertRaises(ValueError):parse_row(text)


if __name__=='__main__':unittest.main()