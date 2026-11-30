from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from tools.decode_slac_stream import FrameDeduplicator, constrained_preamble_start, qpsk_common_phase
from tools.find_slac_candidates import IQStream, find_candidates, normalized_correlation


class SearchTests(unittest.TestCase):
    def test_correlation_accepts_complex_phase_and_rejects_silence(self):
        rng = np.random.default_rng(7)
        template = rng.normal(size=80) + 1j*rng.normal(size=80)
        values = np.zeros(500, dtype=complex)
        values[201:281] = template * np.exp(2.4j)
        score = normalized_correlation(values, template)
        self.assertEqual(int(np.argmax(score)), 201)
        self.assertAlmostEqual(float(score[201]), 1.0, places=6)
        self.assertTrue(np.all(normalized_correlation(np.zeros(500), template) == 0))

    def test_chunk_boundary_retains_single_peak_and_weak_other_frame(self):
        rng = np.random.default_rng(5)
        template = (rng.normal(size=60)+1j*rng.normal(size=60)).astype(np.complex64)
        values = np.zeros(1600, dtype=np.complex64)
        for start, amplitude in [(500, 0.2), (930, 4.0)]:
            values[start:start+60] += amplitude*template
        class Stream:
            samples = len(values)
            def read(self, first, last): return values[first:last]
            def locate(self, sample): return "synthetic.cs8", sample
        found = find_candidates(Stream(), template, 0, 1400, threshold=0.9,
                                prominence=0.1, distance=60, chunk_samples=500)
        self.assertEqual([row["sample"] for row in found], [500, 930])

    def test_restricted_sync_ignores_stronger_neighbor_and_phase(self):
        rng = np.random.default_rng(9)
        template = rng.normal(size=3456)
        values = np.zeros(15000, dtype=complex)
        values[1007:1007+3456] = template * 1j
        values[8000:8000+3456] = template * 20
        self.assertEqual(constrained_preamble_start(values, template, 1000, 150),
                         1007+3455-3072)

    def test_overlap_dedup_preserves_later_identical_retransmission(self):
        dedup = FrameDeduplicator(100)
        self.assertEqual(dedup.accept("same", 10000, "a"), (True, None))
        self.assertEqual(dedup.accept("same", 10060, "b"), (False, "a"))
        self.assertEqual(dedup.accept("same", 40000, "c"), (True, None))
        self.assertEqual(dedup.accept("different", 10000, "d"), (True, None))
        self.assertEqual(dedup.accept("same", None, "unknown"), (True, None))

    def test_qpsk_phase_tracks_unknown_data_across_quadrant_boundary(self):
        rng = np.random.default_rng(42)
        previous = 0.0
        for phase in [0.2, 0.6, 0.9, 1.3, 1.8]:
            symbols = np.exp(1j*(np.pi/4+rng.integers(0, 4, 400)*np.pi/2))
            observed = symbols*np.exp(1j*phase)
            observed += 0.02*(rng.normal(size=400)+1j*rng.normal(size=400))
            actual, coherence = qpsk_common_phase(observed, np.ones(400), previous)
            self.assertAlmostEqual(actual, phase, delta=0.01)
            self.assertGreater(coherence, 0.98)
            previous = actual
        with self.assertRaises(ValueError):
            qpsk_common_phase(np.zeros(400, dtype=complex), np.ones(400))

    def test_report_merge_keeps_retransmissions_and_drops_overlap(self):
        from tools.report_slac_search import merge_verified
        records = [{"preamble_stream_sample": position, "ethernet_sha256": digest,
                    "candidate": name} for position, digest, name in
                   [(9000, "same", "late"), (1000, "same", "first"),
                    (1050, "same", "overlap"), (1000, "other", "different")]]
        accepted, duplicates = merge_verified(records, 10_000_000)
        self.assertEqual(duplicates, 1)
        self.assertEqual([row["candidate"] for row in accepted], ["first", "different", "late"])

    def test_report_requires_explicit_finished_marker_and_consistent_counts(self):
        from tools.report_slac_search import require_complete
        summary = {"run_complete": True, "candidates_processed": 2, "results": [{}, {}],
                   "segments_scanned": [{"selected": 2}], "time_limit_reached": False}
        require_complete(summary)
        for marker in [False, None]:
            with self.assertRaisesRegex(ValueError, "not marked this run complete"):
                require_complete({**summary, "run_complete": marker})
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            require_complete({**summary, "candidates_processed": 1})
        partial = {**summary, "segments_scanned": [{"selected": 3}]}
        with self.assertRaisesRegex(ValueError, "missing selected"):
            require_complete(partial)
        require_complete({**partial, "time_limit_reached": True})

    def test_in_progress_run_rejected_before_any_output_is_created(self):
        from tools.report_slac_search import main
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/"run"
            source.mkdir()
            (source/"summary.json").write_text(json.dumps({"run_complete": False}))
            args = ["report", "--decode-dirs", str(source), "--session", str(root/"unread"),
                    "--output-dir", str(root/"output"), "--tshark", "unused"]
            with patch("sys.argv", args), self.assertRaisesRegex(ValueError, "not marked"):
                main()
            self.assertFalse((root/"output").exists())

    def test_sof_terminal_fields_do_not_label_non_sof_headers(self):
        from tools.report_slac_search import sof_terminal_fields
        bits = [0]*128
        bits[0] = 1
        for first, count, value in [(8, 8, 7), (16, 8, 255), (36, 4, 15)]:
            bits[first:first+count] = [(value >> i) & 1 for i in range(count)]
        self.assertEqual(sof_terminal_fields(bits), {"source_terminal_id": 7,
            "destination_terminal_id": 255, "encryption_key_select": 15})
        bits[0] = 0
        self.assertEqual(sof_terminal_fields(bits), {})

    def test_direction_audit_uses_match_fields_and_keeps_other_source_unknown(self):
        from tools.report_slac_search import audit_directions
        vehicle, station, other = "02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:03"
        parsed = [{"eth.src": vehicle, "eth.dst": station,
                   "homeplug_av.gp.cm_slac_match.pev_mac": vehicle,
                   "homeplug_av.gp.cm_slac_match.evse_mac": station},
                  {"eth.src": vehicle, "eth.dst": "ff:ff:ff:ff:ff:ff"},
                  {"eth.src": station, "eth.dst": vehicle},
                  {"eth.src": other, "eth.dst": vehicle}]
        records = [{"management_type": kind, "is_slac": slac} for kind, slac in
                   [("0x607c", True), ("0x6064", True), ("0x607d", True), ("0x0030", False)]]
        audit = audit_directions(parsed, records, [])
        self.assertEqual(audit["slac_by_sender_role"], {"PEV": 2, "EVSE": 1})
        self.assertEqual([row["direction"] for row in records],
                         ["PEV_to_EVSE", "PEV_to_broadcast", "EVSE_to_PEV", "unknown"])
        self.assertEqual(audit["other_management_by_sender_role"], {"unknown": 1})
        for secret in [vehicle, station, other]:
            self.assertNotIn(secret, json.dumps(audit)+json.dumps(records))
        # A contradictory embedded identity must not establish the role.
        parsed[0]["homeplug_av.gp.cm_slac_match.pev_mac"] = other
        audit = audit_directions(parsed, records, [])
        self.assertEqual(audit["slac_by_sender_role"], {"unknown": 3})

    def make_session(self, root):
        (root/"session.json").write_text(json.dumps({"sample_rate_hz": 10, "center_frequency_hz": 14}))
        original = np.arange(-20, 20, dtype=np.int8).reshape(-1, 2)
        for number, part in enumerate((original[:10], original[10:])):
            path = root/f"segment-{number:06d}.cs8"
            payload = part.tobytes()
            path.write_bytes(payload)
            path.with_suffix(".json").write_text(json.dumps({"stream_byte_start": number*20,
                "byte_count": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}))
        return (original[:, 0].astype(float)+1j*original[:, 1])/128

    def test_sample_window_crosses_segment_boundary_without_gap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = self.make_session(root)
            stream = IQStream(root)
            np.testing.assert_array_equal(stream.read(7, 14), expected[7:14])
            self.assertEqual(stream.locate(10), ("segment-000001.cs8", 0))

    def test_missing_segment_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_session(root)
            (root/"segment-000000.cs8").unlink()
            with self.assertRaises(ValueError):
                IQStream(root)


if __name__ == "__main__":
    unittest.main()
