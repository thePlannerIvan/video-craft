#!/usr/bin/env python3
"""Regression tests for standalone import and CLI invocation of helpers/_internal/render.py."""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
RENDER_PY = SKILL_ROOT / "helpers" / "_internal" / "render.py"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return env


class RenderStandaloneTests(unittest.TestCase):
    def test_cli_help_works_without_pythonpath(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(RENDER_PY), "--help"],
            env=_clean_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("edl", proc.stdout.lower())

    def test_importlib_load_works_without_pythonpath(self) -> None:
        snippet = (
            "import importlib.util\n"
            f"spec = importlib.util.spec_from_file_location('standalone_render', {str(RENDER_PY)!r})\n"
            "assert spec and spec.loader\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "assert hasattr(mod, 'parse_fps') and hasattr(mod, 'is_portrait_source') and hasattr(mod, 'probe_video')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            env=_clean_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
