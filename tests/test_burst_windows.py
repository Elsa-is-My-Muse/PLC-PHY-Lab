"""Selection boundaries that matter for reproducible burst measurements."""
import unittest

import numpy as np

from tools.burst_windows import select_energy_supports


class EnergySupportTests(unittest.TestCase):
    def select(self, starts, powers, **kwargs):
        config = dict(rate=1000000, nfft=4, start=0, stop=100,
                      threshold_db=3, merge_gap_us=0, duration_us=(4, 100), strata=2)
        config.update(kwargs)
        return select_energy_supports(np.array(starts, dtype=np.int64), powers, **config)

    def test_merge_uses_actual_overlapping_frame_support(self):
        # One low-energy frame separates two high runs; the high supports touch.
        result = self.select([0,2,4,6,8,10,12,14,16], [1,1,8,1,8,1,1,1,1])
        self.assertEqual(result['unmerged_run_count'], 2)
        self.assertEqual(result['merged_group_count'], 1)
        group = result['groups'][0]
        self.assertEqual((group['start_saved_sample'], group['stop_saved_sample']), (4,12))
        self.assertEqual(group['above_threshold_frame_count'], 2)
        self.assertEqual(group['span_frame_count'], 3)

    def test_first_duration_qualified_is_selected_not_strongest(self):
        starts = list(range(0,98,2))
        powers = np.ones(49)
        powers[[2,8,9,13,14,25,26]] = [1000,5,5,100,100,5,5]
        result = self.select(starts,powers,duration_us=(6,10))
        selected = result['selected']
        self.assertEqual([r['start_saved_sample'] for r in selected], [16,50])
        self.assertEqual([r['stratum_index'] for r in selected], [0,1])
        self.assertEqual(result['empty_strata'], [])

    def test_stratum_boundary_and_inclusive_gap(self):
        starts=list(range(0,98,2))
        powers=np.ones(49)
        powers[[25,29]]=8
        result=self.select(starts,powers,merge_gap_us=4,duration_us=(4,20))
        self.assertEqual(result['merged_group_count'],1)
        self.assertEqual(result['selected'][0]['start_saved_sample'],50)
        self.assertEqual(result['selected'][0]['stratum_index'],1)
        self.assertEqual(result['selected'][0]['support_duration_us'],12)
        self.assertEqual(result['empty_strata'],[0])

    def test_invalid_frame_inputs_and_zero_median_rejected(self):
        for starts,powers in [([2,2],[1,1]),([2,4],[1,float('nan')]),([2,4],[0,0])]:
            with self.subTest(starts=starts,powers=powers), self.assertRaises(ValueError):
                self.select(starts,powers)


if __name__=='__main__':
    unittest.main()
