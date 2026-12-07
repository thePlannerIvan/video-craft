#!/usr/bin/env python3
"""Property tests for atomic file write/read roundtrips, temp cleanup, and crash-safe overwrites."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
TESTS_DIR = ROOT / "tests"
for p in (str(TESTS_DIR), str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import render_gate  # noqa: E402
import visual_review_feedback  # noqa: E402
from properties import _prop  # noqa: E402


class AtomicIoPropertyTests(unittest.TestCase):
    def test_write_json_atomic_roundtrips_and_survives_mid_write_crash(self) -> None:
        gen = _prop.fixed_dict({
            "snapshot": _prop.text("abc012-", min_size=3, max_size=10),
            "note": _prop.text("中文修订内容abc123", min_size=1, max_size=20),
            "count": _prop.integers(0, 1000),
            "tags": _prop.lists(_prop.text("xyz", min_size=1, max_size=5), min_size=0, max_size=4),
        })

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            counter = [0]

            def prop(doc: dict) -> None:
                counter[0] += 1
                root = base / f"case_{counter[0]}"
                root.mkdir(parents=True, exist_ok=True)
                target = root / "approvals.json"
                initial = {"seed": "preserved", "count": -1}
                render_gate._write_json_atomic(target, initial)
                self.assertEqual(json.loads(target.read_text(encoding="utf-8")), initial)
                self.assertEqual([p.name for p in root.iterdir()], ["approvals.json"])

                # Simulate crash during os.replace -> original must remain intact, temp cleaned up
                with mock.patch.object(os, "replace", side_effect=OSError("simulated crash")):
                    with self.assertRaises(OSError):
                        render_gate._write_json_atomic(target, doc)
                self.assertEqual(json.loads(target.read_text(encoding="utf-8")), initial)
                self.assertEqual([p.name for p in root.iterdir()], ["approvals.json"])

                # Normal write succeeds losslessly with zero leftover temp files
                render_gate._write_json_atomic(target, doc)
                self.assertEqual(json.loads(target.read_text(encoding="utf-8")), doc)
                self.assertEqual([p.name for p in root.iterdir()], ["approvals.json"])

            _prop.forall(gen, prop, examples=45, name="atomic_json_roundtrip_and_crash_safety")

    def test_append_atomic_preserves_prior_lines_and_keeps_backups_out_of_feedback_glob(self) -> None:
        gen = _prop.lists(
            _prop.fixed_dict({
                "chapterId": _prop.sampled_from(("c1", "开场")),
                "text": _prop.text("修改画面文字abc123", min_size=2, max_size=16),
                "step": _prop.integers(1, 20),
            }),
            min_size=1,
            max_size=6,
        )

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            counter = [0]

            def prop(records: list[dict]) -> None:
                counter[0] += 1
                proj = base / f"proj_{counter[0]}"
                expected_by_file: dict[str, list[dict]] = {}
                for rec in records:
                    fname = visual_review_feedback.record_filename(rec["chapterId"])
                    info = visual_review_feedback.save_feedback(proj, fname, rec)
                    expected_by_file.setdefault(fname, []).append(rec)
                    self.assertEqual(info["records"], len(expected_by_file[fname]))

                fb_dir = proj / "feedback"
                # No leftover .tmp files anywhere in feedback/
                self.assertEqual(list(fb_dir.rglob("*.tmp")), [])
                # Backup files live strictly under feedback/.previous/ and never pollute existing_feedback()
                self.assertEqual(
                    visual_review_feedback.existing_feedback(proj),
                    sorted(expected_by_file.keys()),
                )
                for fname, want_list in expected_by_file.items():
                    lines = [
                        json.loads(line)
                        for line in (fb_dir / fname).read_text(encoding="utf-8").splitlines()
                        if line.strip()
                    ]
                    self.assertEqual(lines, want_list)

            _prop.forall(gen, prop, examples=40, name="append_atomic_jsonl_lifecycle")


if __name__ == "__main__":
    unittest.main()
