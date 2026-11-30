"""Validate archived replay evidence without exposing decoded headers or keys."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

script = Path(__file__).with_name("replay.py")
spec = importlib.util.spec_from_file_location("phy_replay", script)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay_dir", type=Path)
    args = parser.parse_args()
    directory = args.replay_dir.resolve()
    summary = json.loads((directory/"summary.json").read_text(encoding="utf-8"))
    assert replay.digest(script) == summary["script_sha256"]
    assert len(summary["reference_sequential"]) == 2
    assert all(row["frame_control_crc24_ok"] and row["payload_crc32_ok"] for row in summary["reference_sequential"])
    assert summary["filtered_20MSps_packet_identical_to_sequential_reference"] is True
    assert summary["reference_tshark_packets"] == [{"frame.number":"1", "frame.len":"122", "eth.type":"0x88e1", "homeplug_av.mmhdr.mmtype":"0x607d"}]
    accepted_headers = 0
    rejected_flips = 0
    for row in summary["probes"]:
        assert row["frame_control_crc24_ok"] == row["independent_crc24_ok"]
        assert not row["mac_exported"] or row["accepted_phy_payload"]
        if not row["independent_crc24_ok"]:
            continue
        bits = json.loads((directory/"probes"/(row["id"]+".fc-bits.local.json")).read_text())
        assert len(bits) == 128 and set(bits) == {0,1}
        assert hashlib.sha256(bytes(bits)).hexdigest() == row["frame_control_bits_sha256"]
        assert replay.crc24_register(bits[:104]) == bits[104:]
        accepted_headers += 1
        for index in range(128):
            corrupt = bits.copy()
            corrupt[index] ^= 1
            assert replay.crc24_register(corrupt[:104]) != corrupt[104:]
            rejected_flips += 1
    local = [row for row in summary["probes"] if row["source_kind"] == "local_hackrf_iq"]
    noise = [row for row in summary["probes"] if row["source_kind"] == "synthetic_noise"]
    assert len(local) == 3 and all(row["independent_crc24_ok"] and not row["accepted_phy_payload"] for row in local)
    assert len(noise) == 3 and all(not row["independent_crc24_ok"] and not row["accepted_phy_payload"] for row in noise)
    for row in local:
        assert replay.digest(replay.ROOT/"data/raw"/row["input_basename"]) == row["input_sha256"]
    result = {
        "schema":"plc-phy-lab.phy-replay-verification.v1", "status":"passed",
        "independently_checked_headers":accepted_headers,
        "single_bit_corruptions_rejected":rejected_flips,
        "local_input_hashes_rechecked":len(local),
        "negative_noise_controls_rejected":len(noise),
        "filtered_reference_ethernet_bytes_match":True,
        "reference_slac_message_type":"0x607d",
        "local_slac_decoded_from_rf":summary["local_slac_decoded_from_rf"],
        "local_v2gtp_decoded_from_rf":summary["local_v2gtp_decoded_from_rf"],
        "summary_sha256":replay.digest(directory/"summary.json"),
        "replay_script_sha256":replay.digest(script),
        "verification_script_sha256":replay.digest(__file__)
    }
    replay.write_json(directory/"verification.json",result)
    print(json.dumps(result,indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())