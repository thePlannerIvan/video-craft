#!/usr/bin/env python3
"""Unit tests for the zero-dependency property engine and ddmin shrinking."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parents[1]
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from properties import _prop  # noqa: E402


class PropEngineTests(unittest.TestCase):
    def test_resolve_seed_uses_env_override_and_deterministic_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROP_SEED", None)
            self.assertEqual(_prop.resolve_seed(), _prop.DEFAULT_SEED)
            self.assertEqual(_prop.resolve_seed(42), 42)
        with mock.patch.dict(os.environ, {"PROP_SEED": "987654"}):
            self.assertEqual(_prop.resolve_seed(), 987654)

    def test_ddmin_shrinks_list_and_nested_int_to_minimal_counterexample(self) -> None:
        # Property: no element in list may be >= 10 when list has length >= 2
        def fails(xs: list[int]) -> bool:
            return len(xs) >= 2 and any(x >= 10 for x in xs)

        initial = [3, 100, 4, 250, 7, 15]
        shrunk = _prop.shrink_value(initial, fails)
        self.assertEqual(len(shrunk), 2)
        self.assertEqual(min(shrunk), 0)
        self.assertEqual(max(shrunk), 10)

    def test_ddmin_shrinks_dict_and_string(self) -> None:
        def fails_doc(doc: dict[str, object]) -> bool:
            text = doc.get("text")
            return isinstance(text, str) and "bad" in text and len(doc.get("items", [])) >= 1

        initial = {
            "extra": 123,
            "items": [1, 2, 3, 4],
            "text": "prefix_bad_suffix",
        }
        shrunk = _prop.shrink_value(initial, fails_doc)
        self.assertNotIn("extra", shrunk)
        self.assertEqual(len(shrunk["items"]), 1)
        self.assertEqual(shrunk["text"], "bad")

    def test_forall_reproduces_with_seed_and_reports_shrunk_counterexample(self) -> None:
        gen = _prop.lists(_prop.integers(0, 100), min_size=1, max_size=8)

        def prop(xs: list[int]) -> None:
            if sum(xs) > 50:
                raise AssertionError(f"sum too large: {sum(xs)}")

        with self.assertRaises(_prop.PropertyFailure) as ctx:
            _prop.forall(gen, prop, examples=60, seed=12345, name="sum_bound")

        msg = str(ctx.exception)
        self.assertIn("PROP_SEED=12345", msg)
        self.assertIn("sum_bound", msg)
        # Shrunk counterexample should have sum == 51
        self.assertEqual(sum(ctx.exception.shrunk), 51)

        # Exact reproducibility with same seed
        with self.assertRaises(_prop.PropertyFailure) as ctx2:
            _prop.forall(gen, prop, examples=60, seed=12345, name="sum_bound")
        self.assertEqual(ctx.exception.initial, ctx2.exception.initial)
        self.assertEqual(ctx.exception.shrunk, ctx2.exception.shrunk)

    def test_shrink_does_not_cross_into_unrelated_precondition_error(self) -> None:
        gen = _prop.tuples(_prop.sampled_from((8000, 16000)), _prop.integers(10, 50))

        def prop(pair: tuple[int, int]) -> None:
            sr, n = pair
            if sr <= 0:
                raise ValueError("invalid sr")
            self.assertLess(n, 20)

        with self.assertRaises(_prop.PropertyFailure) as ctx:
            _prop.forall(gen, prop, examples=20, seed=99, name="shrink_domain_guard")
        self.assertGreater(ctx.exception.shrunk[0], 0)
        self.assertEqual(ctx.exception.shrunk[1], 20)

    def test_structured_generators_produce_valid_domains(self) -> None:
        rng = _prop.make_rng(77)
        for _ in range(20):
            fps = _prop.gen_rational_fps()(rng)
            self.assertGreater(fps, 0)
            edl = _prop.gen_edl()(rng)
            self.assertIn("sources", edl)
            self.assertIn("ranges", edl)
            self.assertTrue(all(r["end"] > r["start"] >= 0 for r in edl["ranges"]))
            geo_case = _prop.gen_geometry_case()(rng)
            self.assertGreater(geo_case["canvas"]["w"], 0)
            self.assertGreater(geo_case["canvas"]["h"], 0)
            pcm, sr = _prop.gen_audio_pcm()(rng)
            self.assertGreater(sr, 0)
            self.assertGreater(len(pcm), 0)


if __name__ == "__main__":
    unittest.main()
