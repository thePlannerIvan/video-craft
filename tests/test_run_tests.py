#!/usr/bin/env python3
"""Behavior and registry-completeness tests for tests/run_tests.py."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = SKILL_ROOT / "tests"
RUNNER = TESTS_DIR / "run_tests.py"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return env


class RunTestsCliTests(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(RUNNER), *args],
            cwd=str(SKILL_ROOT),
            env=_clean_env(),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_list_json_covers_all_test_files_with_disjoint_tiers(self) -> None:
        proc = self._run("--all", "--list", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        tiers = payload["tiers"]
        fast = set(tiers["fast"])
        slow = set(tiers["slow"])
        self.assertEqual(set(tiers.keys()), {"fast", "slow"})

        # Disjoint tiers
        self.assertEqual(fast & slow, set())

        # Every declared file exists
        for rel in fast | slow:
            self.assertTrue((SKILL_ROOT / rel).is_file(), f"Missing declared test: {rel}")

        # Every test_*.py file in tests/ and tests/properties/ is classified (zero orphans)
        discovered = {
            str(p.relative_to(SKILL_ROOT))
            for p in TESTS_DIR.glob("test_*.py")
        }
        prop_dir = TESTS_DIR / "properties"
        if prop_dir.is_dir():
            discovered |= {
                str(p.relative_to(SKILL_ROOT))
                for p in prop_dir.glob("test_*.py")
            }
        self.assertEqual(discovered - (fast | slow), set())

        # Critical invariants: counterexample regression is FAST; heavy media/browser suites are SLOW
        self.assertIn("tests/test_counterexamples_regression.py", fast)
        self.assertIn("tests/test_render_standalone.py", fast)
        self.assertIn("tests/test_run_tests.py", fast)
        for heavy in (
            "tests/test_deliver.py",
            "tests/test_remotion_gates.py",
            "tests/test_review_browser.py",
            "tests/test_debreath_and_voice_polish.py",
        ):
            self.assertIn(heavy, slow)

    def test_fast_json_auto_configures_pythonpath_and_returns_valid_json(self) -> None:
        proc = self._run(
            "--fast",
            "--json",
            "--workers",
            "2",
            "tests/test_timecode.py",
            "tests/test_render_standalone.py",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + "\n" + proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "fast")
        self.assertEqual(payload["workers"], 2)
        self.assertEqual(payload["totals"]["files"], 2)
        self.assertEqual(payload["totals"]["failed_files"], 0)
        self.assertEqual(payload["totals"]["tests_run"], 12)
        self.assertEqual({r["file"] for r in payload["results"]}, {
            "tests/test_timecode.py",
            "tests/test_render_standalone.py",
        })

    def test_slow_list_json_excludes_fast_and_rejects_retired_legacy_flag(self) -> None:
        proc = self._run("--slow", "--list", "--json", "--workers", "4")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "slow")
        self.assertEqual(payload["workers"], 4)
        selected = set(payload["selected"])
        self.assertIn("tests/test_deliver.py", selected)
        self.assertNotIn("tests/test_timecode.py", selected)
        self.assertNotIn("legacy", payload["tiers"])

        retired = self._run("--slow", "--include-legacy")
        self.assertNotEqual(retired.returncode, 0)

    def test_invalid_workers_is_rejected(self) -> None:
        proc = self._run("--fast", "--list", "--workers", "0")
        self.assertNotEqual(proc.returncode, 0)

    def test_unclassified_test_file_is_detected(self) -> None:
        sys.path.insert(0, str(TESTS_DIR))
        import run_tests  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            fake_tests = Path(td) / "tests"
            fake_tests.mkdir()
            (fake_tests / "test_orphan_unregistered.py").write_text("import unittest\n", encoding="utf-8")
            errors = run_tests.validate_registry(tests_root=fake_tests, repo_root=Path(td))
            self.assertTrue(any("test_orphan_unregistered.py" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
