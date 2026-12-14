#!/usr/bin/env python3
"""Unified Fast / Slow tiered test runner for video-craft (Python stdlib only)."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
HELPERS_DIR = SKILL_ROOT / "helpers"
INTERNAL_DIR = HELPERS_DIR / "_internal"
TESTS_DIR = SKILL_ROOT / "tests"

# Pure-logic, contract, gate, static-hygiene, and counterexample suites (<3s total).
FAST_TESTS: tuple[str, ...] = (
    "tests/test_author_spec.py",
    "tests/test_build_and_export.py",
    "tests/test_caption_length.py",
    "tests/test_caption_record_consistency.py",
    "tests/test_counterexamples_regression.py",
    "tests/test_doc_hygiene_v3.py",
    "tests/test_duration_plan.py",
    "tests/test_edit_contracts.py",
    "tests/test_edl_preview_source.py",
    "tests/test_fingerprint_nested.py",
    "tests/test_geometry.py",
    "tests/test_no_published_credentials.py",
    "tests/test_no_stale_helper_refs.py",
    "tests/test_paths.py",
    "tests/test_planners_modules.py",
    "tests/test_remotion_runtime.py",
    "tests/test_render_fps.py",
    "tests/test_render_gate.py",
    "tests/test_render_orientation.py",
    "tests/test_render_standalone.py",
    "tests/test_resolve_vault.py",
    "tests/test_review_playable.py",
    "tests/test_run_tests.py",
    "tests/test_srt_export.py",
    "tests/test_timecode.py",
    "tests/test_timeline_equivalence.py",
    "tests/test_timeline_passthrough.py",
)

# Approximate weights (seconds) for fast-tier LPT batch scheduling across workers.
_FAST_WEIGHTS: dict[str, float] = {
    "tests/test_render_gate.py": 2.3,
    "tests/test_counterexamples_regression.py": 1.6,
    "tests/test_invariants_formal.py": 1.4,
    "tests/properties/test_prop_debreath.py": 1.4,
    "tests/test_edit_contracts.py": 1.1,
    "tests/test_doc_hygiene_v3.py": 0.6,
    "tests/test_build_and_export.py": 0.5,
    "tests/properties/test_prop_edl.py": 0.4,
    "tests/test_run_tests.py": 0.4,
    "tests/test_render_fps.py": 0.3,
    "tests/test_edl_preview_source.py": 0.3,
    "tests/properties/test_prop_atomic_io.py": 0.3,
}

# Media (ffmpeg/ffprobe), Remotion bundling/stills, Playwright browser, and heavy CLI suites.
SLOW_TESTS: tuple[str, ...] = (
    "tests/test_audio_fix.py",
    "tests/test_audio_mix.py",
    "tests/test_audio_welch_and_sniff_audit.py",
    "tests/test_build_review_final_cut.py",
    "tests/test_cut_map.py",
    "tests/test_debreath_and_voice_polish.py",
    "tests/test_declarative_frame_and_hybrid_render.py",
    "tests/test_deliver.py",
    "tests/test_edl_caption_sync.py",
    "tests/test_edl_from_keep.py",
    "tests/test_edl_review.py",
    "tests/test_edl_silence_gate.py",
    "tests/test_edl_word_granularity.py",
    "tests/test_import_srt_timeline.py",
    "tests/test_narration_bed.py",
    "tests/test_remotion_gates.py",
    "tests/test_remotion_live_stage.py",
    "tests/test_render_record.py",
    "tests/test_review_browser.py",
    "tests/test_review_media.py",
    "tests/test_review_template.py",
    "tests/test_segment_fixture.py",
    "tests/test_segment_integrity.py",
    "tests/test_segment_spliced_delivery.py",
    "tests/test_sound_design.py",
    "tests/test_soundscape_manifest_and_spec_lint.py",
    "tests/test_stage_scripts.py",
    "tests/test_thin_visual_gate_and_contact_sheet.py",
    "tests/test_time_source.py",
    "tests/test_unified_storyboard.py",
    "tests/test_visual_guards_and_review_soundscape.py",
    "tests/test_visual_quality_gate.py",
    "tests/test_visual_review_feedback.py",
)

_RAN_RE = re.compile(r"Ran\s+(\d+)\s+tests?\s+in")
_SKIPPED_RE = re.compile(r"skipped=(\d+)")


def configure_sys_path(repo_root: Path = SKILL_ROOT) -> None:
    """Ensure SKILL_ROOT, helpers/, and helpers/_internal/ are on sys.path."""
    helpers = repo_root / "helpers"
    internal = helpers / "_internal"
    for entry in (str(internal), str(helpers), str(repo_root)):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def build_subprocess_env(base_env: dict[str, str] | None = None, repo_root: Path = SKILL_ROOT) -> dict[str, str]:
    """Return an environment dictionary with helpers and helpers/_internal prepended to PYTHONPATH."""
    env = dict(os.environ if base_env is None else base_env)
    helpers = str((repo_root / "helpers").resolve())
    internal = str((repo_root / "helpers" / "_internal").resolve())
    required = [helpers, internal]
    existing = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    merged: list[str] = []
    for p in required + existing:
        if p not in merged:
            merged.append(p)
    env["PYTHONPATH"] = os.pathsep.join(merged)
    return env


def discover_dynamic_fast_tests(tests_root: Path = TESTS_DIR, repo_root: Path = SKILL_ROOT) -> list[str]:
    """Include future property suites (tests/properties/test_*.py) and tests/test_invariants_formal.py in FAST."""
    extra: list[str] = []
    formal = tests_root / "test_invariants_formal.py"
    if formal.is_file():
        extra.append(formal.relative_to(repo_root).as_posix())
    prop_dir = tests_root / "properties"
    if prop_dir.is_dir():
        for p in sorted(prop_dir.glob("test_*.py")):
            extra.append(p.relative_to(repo_root).as_posix())
    return extra


def tier_lists(tests_root: Path = TESTS_DIR, repo_root: Path = SKILL_ROOT) -> dict[str, list[str]]:
    """Return ordered lists of test files per tier, including dynamic property/formal suites."""
    fast = list(FAST_TESTS)
    for rel in discover_dynamic_fast_tests(tests_root=tests_root, repo_root=repo_root):
        if rel not in fast:
            fast.append(rel)
    return {
        "fast": fast,
        "slow": list(SLOW_TESTS),
    }


def discover_test_files(tests_root: Path = TESTS_DIR, repo_root: Path = SKILL_ROOT) -> list[str]:
    """Discover all test_*.py files under tests/ and tests/properties/."""
    found: list[str] = [p.relative_to(repo_root).as_posix() for p in sorted(tests_root.glob("test_*.py"))]
    prop_dir = tests_root / "properties"
    if prop_dir.is_dir():
        found.extend(p.relative_to(repo_root).as_posix() for p in sorted(prop_dir.glob("test_*.py")))
    return sorted(set(found))


def validate_registry(tests_root: Path = TESTS_DIR, repo_root: Path = SKILL_ROOT) -> list[str]:
    """Validate that all discovered test files belong to exactly one tier and exist on disk."""
    tiers = tier_lists(tests_root=tests_root, repo_root=repo_root)
    fast_set = set(tiers["fast"])
    slow_set = set(tiers["slow"])
    errors: list[str] = []

    overlap = sorted(fast_set & slow_set)
    if overlap:
        errors.append(f"Overlapping test files between fast and slow: {overlap}")

    declared = fast_set | slow_set
    for rel in sorted(declared):
        if not (repo_root / rel).is_file():
            errors.append(f"Declared test file does not exist: {rel}")

    discovered = set(discover_test_files(tests_root=tests_root, repo_root=repo_root))
    unclassified = sorted(discovered - declared)
    if unclassified:
        errors.append(f"Unclassified test files (assign to FAST or SLOW): {unclassified}")

    return errors


def _module_name_for_path(rel_path: str) -> str:
    return rel_path.removesuffix(".py").replace("/", ".")


def _run_inprocess_file(rel_path: str, tier: str) -> dict[str, object]:
    """Load and run a single test file in-process using unittest."""
    configure_sys_path(SKILL_ROOT)
    loader = unittest.TestLoader()
    buf = io.StringIO()
    t0 = time.monotonic()
    ok = False
    tests_run = 0
    skipped = 0
    failures = 0
    errors = 0
    output = ""
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            suite = loader.loadTestsFromName(_module_name_for_path(rel_path))
            runner = unittest.TextTestRunner(stream=buf, verbosity=1)
            result = runner.run(suite)
        ok = result.wasSuccessful()
        tests_run = result.testsRun
        skipped = len(result.skipped)
        failures = len(result.failures)
        errors = len(result.errors)
        output = buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        errors = 1
        output = f"Failed to load {rel_path}: {exc}"
    return {
        "file": rel_path,
        "tier": tier,
        "ok": ok,
        "tests_run": tests_run,
        "skipped": skipped,
        "failures": failures,
        "errors": errors,
        "duration_s": round(time.monotonic() - t0, 4),
        "output": "" if ok else output.strip(),
    }


def _batch_worker_main(files_json: str, tier: str) -> int:
    files = json.loads(files_json)
    results = [_run_inprocess_file(rel, tier) for rel in files]
    sys.stdout.write(json.dumps(results))
    sys.stdout.flush()
    return 0 if all(r["ok"] for r in results) else 1


def _partition_fast_batches(files: list[str], workers: int) -> list[list[str]]:
    if workers <= 1 or len(files) <= 1:
        return [list(files)]
    pool_count = min(workers, len(files))
    batches: list[list[str]] = [[] for _ in range(pool_count)]
    loads = [0.0] * pool_count
    ordered = sorted(files, key=lambda rel: _FAST_WEIGHTS.get(rel, 0.08), reverse=True)
    for rel in ordered:
        idx = min(range(pool_count), key=loads.__getitem__)
        batches[idx].append(rel)
        loads[idx] += _FAST_WEIGHTS.get(rel, 0.08)
    return [b for b in batches if b]


def _run_fast_batch_subprocess(batch: list[str], env: dict[str, str]) -> list[dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--_batch-worker", json.dumps(batch), "--_batch-tier", "fast"],
        cwd=str(SKILL_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return [{
            "file": rel,
            "tier": "fast",
            "ok": False,
            "tests_run": 0,
            "skipped": 0,
            "failures": 0,
            "errors": 1,
            "duration_s": 0.0,
            "output": (proc.stderr or proc.stdout).strip(),
        } for rel in batch]


def _parse_unittest_counts(stderr_text: str) -> tuple[int, int]:
    ran_m = _RAN_RE.search(stderr_text)
    tests_run = int(ran_m.group(1)) if ran_m else 0
    skip_m = _SKIPPED_RE.search(stderr_text)
    skipped = int(skip_m.group(1)) if skip_m else 0
    return tests_run, skipped


def _run_slow_subprocess(rel_path: str, tier: str, env: dict[str, str], timeout_s: int = 360) -> dict[str, object]:
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", rel_path],
            cwd=str(SKILL_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        dt = time.monotonic() - t0
        combined = (proc.stderr or "") + ("\n" + proc.stdout if proc.stdout else "")
        tests_run, skipped = _parse_unittest_counts(combined)
        ok = proc.returncode == 0
        return {
            "file": rel_path,
            "tier": tier,
            "ok": ok,
            "tests_run": tests_run,
            "skipped": skipped,
            "failures": 0 if ok else 1,
            "errors": 0,
            "duration_s": round(dt, 4),
            "output": "" if ok else combined.strip(),
        }
    except subprocess.TimeoutExpired:
        return {
            "file": rel_path,
            "tier": tier,
            "ok": False,
            "tests_run": 0,
            "skipped": 0,
            "failures": 0,
            "errors": 1,
            "duration_s": round(time.monotonic() - t0, 4),
            "output": f"Timed out after {timeout_s}s",
        }


def _resolve_targets(
    mode: str,
    targets: list[str],
    tiers: dict[str, list[str]],
) -> list[tuple[str, str]]:
    """Return ordered list of (rel_path, tier_name) pairs to run."""
    selected: list[tuple[str, str]] = []
    if mode in ("fast", "all"):
        selected.extend((f, "fast") for f in tiers["fast"])
    if mode in ("slow", "all"):
        selected.extend((f, "slow") for f in tiers["slow"])

    if not targets:
        return selected

    normalized = {Path(t).as_posix().lstrip("./") for t in targets}
    available = {f: tier for f, tier in selected}
    # Allow explicit targeting even across tiers if the caller names a file directly.
    all_map = {f: t_name for t_name, flist in tiers.items() for f in flist}
    filtered: list[tuple[str, str]] = []
    for t in targets:
        norm = Path(t).as_posix().lstrip("./")
        if norm in available:
            filtered.append((norm, available[norm]))
        elif norm in all_map:
            filtered.append((norm, all_map[norm]))
        else:
            raise ValueError(f"Unknown test target (not in registry): {t}")
    # Preserve deterministic deduplication
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for f, t_name in filtered:
        if f not in seen and f in normalized:
            seen.add(f)
            out.append((f, t_name))
    return out


def run_tiers(
    *,
    mode: str,
    workers: int,
    targets: list[str] | None = None,
    list_only: bool = False,
) -> dict[str, object]:
    """Execute or list the requested test tiers and return a structured summary dict."""
    tiers = tier_lists()
    reg_errors = validate_registry()
    if reg_errors:
        return {
            "ok": False,
            "mode": mode,
            "workers": workers,
            "duration_s": 0.0,
            "registry_errors": reg_errors,
            "tiers": tiers,
            "selected": [],
            "totals": {"files": 0, "passed_files": 0, "failed_files": 0, "tests_run": 0, "skipped": 0},
            "results": [],
        }

    pair_list = _resolve_targets(mode, targets or [], tiers)
    selected_files = [f for f, _ in pair_list]

    if list_only:
        return {
            "ok": True,
            "mode": mode,
            "workers": workers,
            "duration_s": 0.0,
            "tiers": tiers,
            "selected": selected_files,
            "totals": {
                "files": len(selected_files),
                "passed_files": 0,
                "failed_files": 0,
                "tests_run": 0,
                "skipped": 0,
            },
            "results": [],
        }

    env = build_subprocess_env()
    t0 = time.monotonic()
    fast_files = [f for f, tier in pair_list if tier == "fast"]
    slow_pairs = [(f, tier) for f, tier in pair_list if tier != "fast"]
    results: list[dict[str, object]] = []

    if fast_files:
        batches = _partition_fast_batches(fast_files, workers)
        with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as pool:
            for batch_res in pool.map(lambda b: _run_fast_batch_subprocess(b, env), batches):
                results.extend(batch_res)

    if slow_pairs:
        with ThreadPoolExecutor(max_workers=min(workers, len(slow_pairs))) as pool:
            slow_res = list(pool.map(lambda p: _run_slow_subprocess(p[0], p[1], env), slow_pairs))
            results.extend(slow_res)

    order = {f: idx for idx, f in enumerate(selected_files)}
    results.sort(key=lambda r: order.get(str(r["file"]), 999999))
    wall_s = round(time.monotonic() - t0, 4)

    passed_files = sum(1 for r in results if r["ok"])
    failed_files = len(results) - passed_files
    tests_run = sum(int(r["tests_run"]) for r in results)
    skipped = sum(int(r["skipped"]) for r in results)

    return {
        "ok": failed_files == 0,
        "mode": mode,
        "workers": workers,
        "duration_s": wall_s,
        "tiers": tiers,
        "selected": selected_files,
        "totals": {
            "files": len(results),
            "passed_files": passed_files,
            "failed_files": failed_files,
            "tests_run": tests_run,
            "skipped": skipped,
        },
        "results": results,
    }


def _positive_int(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer value: {raw!r}") from exc
    if val < 1:
        raise argparse.ArgumentTypeError("--workers must be >= 1")
    return val


def _print_human(summary: dict[str, object], list_only: bool) -> None:
    if summary.get("registry_errors"):
        for err in summary["registry_errors"]:  # type: ignore[union-attr]
            print(f"ERROR: {err}", file=sys.stderr)
        return

    if list_only:
        print(f"Mode: {summary['mode']} ({len(summary['selected'])} files)")  # type: ignore[arg-type]
        for rel in summary["selected"]:  # type: ignore[union-attr]
            print(f"  {rel}")
        return

    for item in summary["results"]:  # type: ignore[union-attr]
        status = "PASS" if item["ok"] else "FAIL"
        print(
            f"[{status}] {item['file']} ({item['tier']}, "
            f"{item['tests_run']} tests, {item['duration_s']:.3f}s)"
        )
        if not item["ok"] and item.get("output"):
            print(item["output"])
            print("-" * 60)

    totals = summary["totals"]  # type: ignore[assignment]
    print(
        f"\n{summary['mode'].upper()}: {totals['passed_files']}/{totals['files']} files passed, "
        f"{totals['tests_run']} tests ({totals['skipped']} skipped) in {summary['duration_s']:.3f}s"
    )


def main(argv: list[str] | None = None) -> int:
    default_workers = min(8, os.cpu_count() or 4)
    ap = argparse.ArgumentParser(description="Video Craft Fast/Slow tiered test runner.")
    mode_group = ap.add_mutually_exclusive_group()
    mode_group.add_argument("--fast", action="store_true", help="Run FAST tier (pure logic/contracts/proofs, <3s).")
    mode_group.add_argument("--slow", action="store_true", help="Run SLOW tier (FFmpeg/Remotion/Playwright).")
    mode_group.add_argument("--all", action="store_true", help="Run both FAST and SLOW tiers.")
    ap.add_argument("--json", action="store_true", help="Emit machine-readable JSON to stdout.")
    ap.add_argument("--workers", type=_positive_int, default=default_workers, help=f"Worker concurrency (default: {default_workers}).")
    ap.add_argument("--list", action="store_true", help="List selected test files without executing them.")
    ap.add_argument("--_batch-worker", help=argparse.SUPPRESS)
    ap.add_argument("--_batch-tier", default="fast", help=argparse.SUPPRESS)
    ap.add_argument("targets", nargs="*", help="Optional specific test file paths to run.")
    args = ap.parse_args(argv)

    if args._batch_worker is not None:
        return _batch_worker_main(args._batch_worker, args._batch_tier)

    mode = "all" if args.all else ("slow" if args.slow else "fast")
    try:
        summary = run_tiers(
            mode=mode,
            workers=args.workers,
            targets=args.targets,
            list_only=args.list,
        )
    except ValueError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_human(summary, list_only=args.list)

    if summary.get("registry_errors"):
        return 2
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
