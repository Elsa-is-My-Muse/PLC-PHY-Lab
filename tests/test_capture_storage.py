import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.capture_storage import inventory, is_link


class CaptureStorageTests(unittest.TestCase):
    def test_counts_types_sorts_and_never_changes_sources(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            for key, size in [("small",4),("large",20)]:
                folder=root/key; folder.mkdir()
                (folder/"stream.cs8").write_bytes(bytes(size))
                (folder/"status.json").write_text(json.dumps({"running":False,"phase":"stopped"}))
            (root/"small"/"nested").mkdir()
            (root/"small"/"nested"/"test.CF32").write_bytes(bytes(8))
            before={str(p):p.read_bytes() for p in root.rglob("*") if p.is_file()}
            result=inventory(root)
            self.assertEqual(result["total_iq_bytes"],32)
            self.assertEqual([r["directory"] for r in result["sessions"]],["large","small"])
            self.assertEqual(result["sessions"][1]["iq_files"],2)
            self.assertEqual(result["sessions"][0]["state_from_status_file"],"closed_reported")
            self.assertEqual(before,{str(p):p.read_bytes() for p in root.rglob("*") if p.is_file()})

    def test_unknown_and_running_are_not_deletion_approval(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            for key, text in [("active",'{"running":true}'),("broken","{"),("list","[]")]:
                (root/key).mkdir(); (root/key/"status.json").write_text(text)
            rows={r["directory"]:r for r in inventory(root)["sessions"]}
            self.assertEqual(rows["active"]["state_from_status_file"],"recording_or_stale")
            self.assertEqual(rows["broken"]["state_from_status_file"],"unknown")
            self.assertEqual(rows["list"]["state_from_status_file"],"unknown")

    def test_excludes_link_like_directory(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name); (root/"linked").mkdir(); (root/"linked"/"stream.cs8").write_bytes(bytes(20))
            with patch("tools.capture_storage.is_link", side_effect=lambda p: p.name=="linked"):
                self.assertEqual(inventory(root)["total_iq_bytes"],0)

    def test_rejects_file_root(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)/"file"; root.write_bytes(b"a")
            with self.assertRaises(ValueError): inventory(root)


if __name__ == "__main__": unittest.main()
