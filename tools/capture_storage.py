"""List capture disk use without modifying or deleting any captured data."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat

IQ_SUFFIXES = {".cs8", ".cf32", ".cfile", ".iq", ".raw"}


def is_link(path):
    # Python 3.11 lacks Path.is_junction; exclude Windows reparse points too.
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def inventory(root):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Capture root must be a directory")
    rows = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or is_link(directory):
            continue
        iq_bytes = other_bytes = iq_count = 0
        for parent, directories, files in os.walk(directory, followlinks=False):
            directories[:] = [name for name in directories if not is_link(Path(parent) / name)]
            for name in files:
                path = Path(parent) / name
                if is_link(path):
                    continue
                size = path.stat().st_size
                if path.suffix.lower() in IQ_SUFFIXES:
                    iq_bytes += size
                    iq_count += 1
                else:
                    other_bytes += size
        state = "unknown"
        try:
            status = json.loads((directory / "status.json").read_text(encoding="utf-8-sig"))
            if status.get("running") is True:
                state = "recording_or_stale"
            elif status.get("running") is False and status.get("phase") == "stopped":
                state = "closed_reported"
        except (OSError, ValueError, AttributeError):
            pass
        rows.append({"directory": directory.name, "iq_bytes": iq_bytes,
                     "iq_files": iq_count, "other_bytes": other_bytes,
                     "state_from_status_file": state})
    rows.sort(key=lambda row: (-row["iq_bytes"], row["directory"]))
    return {"schema": "plc-phy-lab.capture-storage.v1",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "root": str(root), "free_bytes": shutil.disk_usage(root).free,
            "iq_suffixes": sorted(IQ_SUFFIXES),
            "scope": "Immediate capture subdirectories, recursively; links and junctions excluded",
            "note": "Read-only snapshot. Status can be stale; no deletion eligibility is inferred. Active file sizes may lag.",
            "total_iq_bytes": sum(row["iq_bytes"] for row in rows),
            "total_other_bytes": sum(row["other_bytes"] for row in rows),
            "sessions": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output-json", type=Path)
    args = parser.parse_args()
    if args.output_json is not None and args.output_json.exists():
        parser.error("Output JSON already exists; choose a new filename")
    report = inventory(args.root)
    print(f'Root: {report["root"]}')
    print(f'IQ: {report["total_iq_bytes"]/1e9:.3f} GB ({report["total_iq_bytes"]/2**30:.3f} GiB); free: {report["free_bytes"]/2**30:.3f} GiB')
    print(f'{"IQ GiB":>9} {"files":>6} {"status":<20} directory')
    for row in report["sessions"]:
        print(f'{row["iq_bytes"]/2**30:9.3f} {row["iq_files"]:6d} {row["state_from_status_file"]:<20} {row["directory"]}')
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        with args.output_json.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
