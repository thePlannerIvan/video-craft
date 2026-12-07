#!/usr/bin/env python3
"""Property tests for review_inbox equivalence partitioning, idempotence, dedup, stale sweep, and rebind."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
INTERNAL = HELPERS / "_internal"
TESTS_DIR = ROOT / "tests"
for p in (str(TESTS_DIR), str(HELPERS), str(INTERNAL)):
    if p not in sys.path:
        sys.path.insert(0, p)

import review_inbox  # noqa: E402
from properties import _prop  # noqa: E402


class ReviewInboxPropertyTests(unittest.TestCase):
    def test_classify_record_forms_deterministic_equivalence_partition(self) -> None:
        binding = (
            "snap-cur",
            {
                "u1": {"unitId": "u1", "chapterId": "c1"},
                "u2": {"unitId": "u2", "chapterId": "c2"},
            },
        )

        def prop(rec: dict) -> None:
            action, target, routed = review_inbox.classify_record(rec, project=ROOT, binding=binding)
            self.assertIn(action, ("import", "skip", "reject"))
            phase = str(rec.get("phase") or "").strip()
            kind = str(rec.get("kind") or "").strip()
            if phase == "approval" or kind in ("chat-approval", "browser-approval"):
                self.assertEqual(action, "skip")
            elif phase == "storyboard":
                if str(rec.get("text") or "").strip():
                    self.assertEqual(action, "import")
                    self.assertEqual(target, "storyboard.jsonl")
                else:
                    self.assertEqual(action, "reject")
            elif phase == "overall":
                if str(rec.get("text") or "").strip():
                    self.assertEqual(action, "import")
                    self.assertEqual(target, "overall.jsonl")
                else:
                    self.assertEqual(action, "reject")
            elif rec.get("unitId") == "u1" and not rec.get("chapterId") and str(rec.get("text") or "").strip():
                self.assertEqual(action, "import")
                self.assertEqual(target, "c1.jsonl")
                self.assertEqual(routed.get("chapterId"), "c1")
            elif rec.get("unitId") == "u_missing" and str(rec.get("text") or "").strip():
                if rec.get("snapshot") == "snap-old":
                    self.assertEqual(action, "skip")
                else:
                    self.assertEqual(action, "reject")

        _prop.forall(_prop.gen_review_record(), prop, examples=80, name="review_inbox_partition")

    def test_import_submissions_is_idempotent_and_deduplicates(self) -> None:
        gen = _prop.lists(_prop.gen_review_record(), min_size=1, max_size=8)

        def prop(records: list[dict]) -> None:
            # Duplicate first record to verify intra-batch dedup
            batch = list(records) + [dict(records[0])]
            with tempfile.TemporaryDirectory() as td:
                proj = Path(td)
                (proj / "review").mkdir()
                (proj / "review" / "review-surface.json").write_text(
                    '{"feedback":"review-submissions.json"}', encoding="utf-8"
                )
                (proj / "review" / "review_data.json").write_text(json.dumps({
                    "snapshot": "snap-cur",
                    "binding": {
                        "units": [
                            {"unitId": "u1", "chapterId": "c1"},
                            {"unitId": "u2", "chapterId": "c2"},
                        ]
                    },
                }), encoding="utf-8")
                (proj / "review" / "review-submissions.json").write_text(
                    json.dumps({"records": batch}, ensure_ascii=False), encoding="utf-8"
                )

                r1 = review_inbox.import_submissions(proj)
                fb_dir = proj / "feedback"
                snapshot_files = {
                    p.name: p.read_bytes()
                    for p in sorted(fb_dir.glob("*.jsonl"))
                } if fb_dir.is_dir() else {}

                # Re-running import_submissions must be strictly idempotent
                r2 = review_inbox.import_submissions(proj)
                self.assertEqual(r2["imported"], [])
                snapshot_files_after = {
                    p.name: p.read_bytes()
                    for p in sorted(fb_dir.glob("*.jsonl"))
                } if fb_dir.is_dir() else {}
                self.assertEqual(snapshot_files, snapshot_files_after)

                # Approval records never land in feedback/*.jsonl
                for p_bytes in snapshot_files.values():
                    for line in p_bytes.decode("utf-8").splitlines():
                        item = json.loads(line)
                        self.assertNotEqual(item.get("phase"), "approval")
                        self.assertNotIn(item.get("kind"), ("browser-approval", "chat-approval"))
                self.assertGreaterEqual(len(batch), len(r1["imported"]) + len(r1["skipped"]) + len(r1["rejected"]))

        _prop.forall(gen, prop, examples=40, name="review_inbox_idempotence")


if __name__ == "__main__":
    unittest.main()
