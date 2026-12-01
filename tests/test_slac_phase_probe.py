"""Numerical checks for the bounded, blind phase-slope experiment."""
from pathlib import Path
import importlib.util
import unittest
import numpy as np

path = Path(__file__).resolve().parents[1]/"experiments/EXP-0012-bidirectional-slac-reception/probe_phase_slope.py"
spec = importlib.util.spec_from_file_location("phase_probe", path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class PhaseSlopeTests(unittest.TestCase):
    def candidate_inputs(self):
        baseline = {"sample_rate_hz": 16000000, "center_frequency_hz": 14000000}
        row = {"file": "stream.cs8", "candidate_sample": 1234,
               "candidate_stream_sample": 1234, "candidate_score": 0.4,
               "source_segments": [{"file": "stream.cs8", "sha256": "test-digest"}]}
        return baseline, row

    def test_probe_keeps_default_path_without_notch(self):
        baseline, row = self.candidate_inputs()
        manifest, options = probe.probe_candidate(baseline, row)
        self.assertEqual(options, [])
        self.assertNotIn("input_preprocessing", manifest)
        self.assertEqual(manifest["sources"], row["source_segments"])
        self.assertEqual(manifest["candidates"][0]["stream_sample"], 1234)

    def test_probe_replays_exact_notch_metadata(self):
        from tools.iq_notch import ComplexNotch
        baseline, row = self.candidate_inputs()
        baseline["input_preprocessing"] = ComplexNotch(16000000, 14000000, 16000000).description
        manifest, options = probe.probe_candidate(baseline, row)
        self.assertEqual(manifest["input_preprocessing"], baseline["input_preprocessing"])
        self.assertEqual(options, ["--notch-rf-hz", "16000000.0"])

    def test_probe_rejects_changed_preprocessing(self):
        from tools.iq_notch import ComplexNotch
        baseline, row = self.candidate_inputs()
        baseline["input_preprocessing"] = ComplexNotch(16000000, 14000000, 16000000).description
        baseline["input_preprocessing"]["pole_radius"] = 0.9
        with self.assertRaisesRegex(ValueError, "exactly"):
            probe.probe_candidate(baseline, row)

    def test_known_frequency_with_unknown_phase_and_initial_quadrant(self):
        for mode in (0, 1, 2):
            # Form actual sample times independently of the fitting routine.
            cursor = 0
            times = []
            for index in range(19):
                prefix = 567 if index < 2 or mode == 2 else 417
                times.append((cursor+prefix+1536)/75e6)
                cursor += prefix+3072
            for quarter_turn in (-2, -1, 0, 1, 2):
                phase = 0.17+quarter_turn*np.pi/2+2*np.pi*(-960)*np.asarray(times)
                result = probe.phase_fit(phase, np.linspace(0.3,0.8,19), mode)
                self.assertAlmostEqual(result["residual_cfo_hypothesis_hz"], -960, places=8)
                self.assertLess(result["phase_fit_rms_degrees"], 1e-10)

    def test_invalid_observations_do_not_produce_a_correction(self):
        for phases, coherences, mode in [([0]*3,[1]*3,0),([0]*4,[1]*5,0),
                ([0,0,float("nan"),0],[1]*4,0),([0]*4,[0]*4,0),
                ([0]*4,[2]*4,0),([0]*4,[1]*4,9)]:
            with self.assertRaises(ValueError):
                probe.phase_fit(phases, coherences, mode)


if __name__ == "__main__":
    unittest.main()
