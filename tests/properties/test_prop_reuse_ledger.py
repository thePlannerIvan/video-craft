#!/usr/bin/env python3
"""Property tests for ReuseLedger 5s anti-reuse enforcement and inventory accounting."""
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

import _reuse  # noqa: E402
import film  # noqa: E402
from properties import _prop  # noqa: E402


class ReuseLedgerPropertyTests(unittest.TestCase):
    def test_reuse_ledger_matches_exact_5s_clip_gap_and_photo_uniqueness(self) -> None:
        self.assertIs(film.ReuseLedger, _reuse.ReuseLedger)

        def prop(shots: list[dict]) -> None:
            ledger = _reuse.ReuseLedger(min_gap=5.0)
            history: dict[str, list[tuple[str, float]]] = {}
            for sh in shots:
                fpath = Path("/virtual_media") / sh["path"].lstrip("/")
                reason = ledger.note(fpath, sh["kind"], sh["in_point"], sh["seq"])
                key = str(fpath.resolve())
                prev = history.setdefault(key, [])
                should_conflict = any(
                    (sh["kind"] == "photo" or pk == "photo" or abs(sh["in_point"] - pi) < 5.0)
                    for pk, pi in prev
                )
                if should_conflict:
                    self.assertIsNotNone(reason, f"expected conflict for {sh}")
                else:
                    self.assertIsNone(reason, f"unexpected conflict for {sh}: {reason}")
                prev.append((sh["kind"], float(sh["in_point"])))

        _prop.forall(_prop.gen_reuse_shots(min_shots=2, max_shots=10), prop, examples=80, name="reuse_ledger_5s")

    def test_inventory_files_respects_project_root_boundary_and_resolves_rows(self) -> None:
        gen = _prop.tuples(
            _prop.sampled_from(("sub_a", "sub_b/nested")),
            _prop.text("abcdef0123", min_size=4, max_size=8),
            _prop.booleans(),
        )

        with tempfile.TemporaryDirectory() as td:
            outer = Path(td)
            (outer / _reuse.INVENTORY_NAME).write_text('{"rows":[]}', encoding="utf-8")
            counter = [0]

            def prop(case: tuple[str, str, bool]) -> None:
                subdir, stem, use_relative = case
                counter[0] += 1
                proj = outer / f"proj_{counter[0]}"
                edit = proj / "edit"
                mat_dir = proj / "materials" / subdir
                edit.mkdir(parents=True)
                mat_dir.mkdir(parents=True)
                mat = mat_dir / f"{stem}.mp4"
                mat.write_bytes(b"0")
                inv = mat_dir / _reuse.INVENTORY_NAME
                inv.write_text(json.dumps({
                    "rows": [
                        {
                            "path": mat.name if use_relative else str(mat),
                            "name": mat.name,
                            "usable": True,
                        }
                    ]
                }), encoding="utf-8")

                found_invs = _reuse.inventory_files(mat, edit)
                self.assertEqual(found_invs, [inv.resolve()])
                self.assertNotIn((outer / _reuse.INVENTORY_NAME).resolve(), found_invs)

                cache: dict = {}
                hit = _reuse.inventory_row(mat, edit, cache)
                self.assertIsNotNone(hit)
                assert hit is not None
                self.assertEqual(hit[0], inv.resolve())
                self.assertEqual(hit[2], 1)

            _prop.forall(gen, prop, examples=45, name="inventory_boundary_and_resolution")


if __name__ == "__main__":
    unittest.main()
