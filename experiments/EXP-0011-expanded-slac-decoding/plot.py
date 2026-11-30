"""Plot sanitized report positions, not RF timestamps or a complete session."""
from pathlib import Path
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    evidence = Path(__file__).resolve().parent/"evidence"
    report = json.loads((evidence/"report.json").read_text(encoding="utf-8"))
    kinds = ["CM_SLAC_PARM.REQ", "CM_START_ATTEN_CHAR.IND", "CM_MNBC_SOUND.IND",
             "CM_ATTEN_CHAR.RSP", "CM_SLAC_MATCH.REQ", "CC_ASSOC.REQ", "CM_ENCRYPTED_PAYLOAD.IND"]
    fig, ax = plt.subplots(figsize=(12, 6), layout="constrained")
    for frame in report["frames"]:
        label = frame["message_name"]
        ax.scatter(frame["saved_sample_seconds"], kinds.index(label), s=45,
                   color="#1976bf" if frame["is_slac"] else "#73818b")
    failed = [row for row in report["attempts"] if row["stage"] == "payload_crc_failure"]
    ax.scatter([row["preamble_stream_sample"]/report["sample_rate_hz"] for row in failed],
               [7]*len(failed), color="#ce4141", marker="x", s=50)
    ax.set_yticks(range(8), kinds+["STEI=1: payload CRC failed"])
    ax.invert_yaxis()
    ax.set_xlabel("Saved-sample position (s); not exact RF time")
    ax.set_title("Local HackRF IQ: 13 vehicle-side SLAC + 2 other management records\n"
                 "9 other-terminal candidates: header CRC passed, payload CRC failed")
    ax.grid(axis="x", alpha=0.25)
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(evidence/"slac-timeline.png", dpi=140)
    plt.close(fig)


if __name__ == "__main__":
    main()
