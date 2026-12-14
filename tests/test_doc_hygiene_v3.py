#!/usr/bin/env python3
"""Black-box v3 documentation hygiene & single-source-of-truth guardrails for `video-craft`."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _active_docs() -> dict[str, str]:
    """Return relative-path -> text for active `video-craft` workflow docs."""
    paths = [ROOT / "SKILL.md", ROOT / "README.md"]
    for p in sorted((ROOT / "references").glob("*.md")):
        if p.name == "gotchas-index.md":
            continue
        paths.append(p)
    paths.extend(sorted((ROOT / "docs" / "adr").glob("*.md")))
    return {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for p in paths if p.is_file()}


class DocHygieneV3Tests(unittest.TestCase):
    def test_no_retired_upstream_or_obsolete_handoff_script(self) -> None:
        docs = _active_docs()
        hits: list[str] = []
        for rel, text in docs.items():
            for token in (
                "video-idea-system",
                "check-handoff-artifacts.mjs",
                "planners-ppt-hell",
                "video-manager",
                "planners-method-wiki",
                "PLANNERS_NO_AUTO_INSTALL",
            ):
                if token in text:
                    hits.append(f"{rel}: contains retired or private `{token}`")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_no_zombie_density_panel_instructions(self) -> None:
        docs = _active_docs()
        patterns = (
            'phase: "density"',
            "density.jsonl",
            "五档密度",
            "5档密度",
            "5 档密度",
            "五档画面密度",
        )
        hits: list[str] = []
        for rel, text in docs.items():
            for pat in patterns:
                if pat in text:
                    hits.append(f"{rel}: contains zombie density UI instruction `{pat}`")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_no_retired_three_mode_routing_in_active_docs(self) -> None:
        docs = _active_docs()
        retired_tokens = (
            "pure-talking",
            "footage-montage",
            "keyframe-svg",
            "生产模式",
            "三选一",
            "import-svg",
            "remotion_svg_scene",
            "StaticSvgReference",
            "--route video",
            "pages/*.svg",
            "_internal/02_svg_source",
            "高频防线",
            "渲染闸门",
            "审阅闸门",
            "活舞台",
            "审阅页",
            "项目身份证",
            "全片型通用",
            "Look-Dev",
            "look-dev",
            "film.py lookdev",
            "lookdev --verify",
            "check_screen_text",
            "--only screen-text",
            "Q1_FONT_SIZE",
            "Q3_SAFEZONE",
            "Q3_ANCHOR_BOUNDS",
            "recompose_plan",
            "review_slices",
            "verify_av",
            "render_cut",
        )
        hits: list[str] = []
        for rel, text in docs.items():
            for tok in retired_tokens:
                if tok in text:
                    hits.append(f"{rel}: contains retired token `{tok}`")
        # Entry SKILL.md and README.md must not route on legacy `production_mode` field either.
        for entry in ("SKILL.md", "README.md"):
            if "production_mode" in docs[entry]:
                hits.append(f"{entry}: contains legacy `production_mode`")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_authoritative_composable_capabilities_matrix_and_no_duplication(self) -> None:
        docs = _active_docs()
        skill_md = docs["SKILL.md"]
        for required in (
            "剪口播",
            "footage",
            "motion",
            "screen-demo",
            "frame.py",
            "视觉自检",
            "Voice Polish",
            "Visual Soundscape",
            "storyboard.json",
        ):
            self.assertIn(required, skill_md, f"SKILL.md missing v3.3 core concept `{required}`")

        # Sub-references should not duplicate the full capabilities selection matrix table.
        row_re = re.compile(r"(?m)^\|.*\|$")
        duplicated: list[str] = []
        for rel, text in docs.items():
            if not rel.startswith("references/"):
                continue
            cap_rows = [
                row for row in row_re.findall(text)
                if sum(1 for cap in ("`footage`", "`motion`", "`screen-demo`") if cap in row) == 1
            ]
            has_footage_row = any("`footage`" in r for r in cap_rows)
            has_motion_row = any("`motion`" in r for r in cap_rows)
            has_demo_row = any("`screen-demo`" in r for r in cap_rows)
            if has_footage_row and has_motion_row and has_demo_row:
                duplicated.append(rel)
        self.assertEqual(
            duplicated,
            [],
            f"Capability matrix table duplicated in references (use single-hop pointer to SKILL.md): {duplicated}",
        )

    def test_no_landscape_pixel_hardcodes_and_frame_single_source(self) -> None:
        docs = _active_docs()
        banned_hardcodes = (
            "1920×1080",
            "1920x1080",
            "0,0,620,1080",
            "0,885,1920,195",
            "620px",
            "0..620",
            "500/620/880",
            'data-speaker-width="608"',
            'data-width="1920"',
            'data-height="1080"',
        )
        hits: list[str] = []
        for rel, text in docs.items():
            for pat in banned_hardcodes:
                if pat in text:
                    hits.append(f"{rel}: contains landscape hardcode `{pat}`")
        self.assertEqual(hits, [], "\n".join(hits))

        for rel in (
            "references/intake-and-frames.md",
            "references/visual-grammar.md",
            "references/visual-checks.md",
            "references/montage-route.md",
            "references/review-and-delivery.md",
        ):
            self.assertIn("frame.py", docs[rel], f"{rel} must point to frame.py as single geometry source")

    def test_tools_and_architecture_accurately_reflect_v3_cli_surface(self) -> None:
        docs = _active_docs()
        for rel in ("references/tools.md", "references/architecture.md"):
            text = docs[rel]
            for marker in (
                "audio_mix.py",
                "sound_design.py",
                "film.py",
                "deliver.py",
                "audio_fix.py",
                "storyboard.json",
                "视觉自检",
                "Voice Polish",
                "Visual Soundscape",
                "Q_FONT_GLYPH_COVERAGE",
                "contact_sheet",
                "bgColor",
            ):
                self.assertIn(marker, text, f"{rel} missing v3.3 CLI/capability marker `{marker}`")

        tools_md = docs["references/tools.md"]
        for marker in ("summary", "proxy", "make-sfx", "--help", "--sniff-audit", "--duck-windows", "assets/frames/", "cue_presets"):
            self.assertIn(marker, tools_md, f"references/tools.md missing v3.3 CLI subcommand/marker `{marker}`")
        for retired in ("lookdev", "Look-Dev", "import-svg", "check_screen_text"):
            self.assertNotIn(retired, tools_md, f"references/tools.md still contains retired `{retired}`")
        self.assertRegex(
            tools_md,
            r"兼容[^\n]*audio_fix\.py",
            "references/tools.md must clearly mark audio_fix.py compatibility role",
        )

    def test_v3_3_thin_core_aesthetics_fonts_and_audio_docs(self) -> None:
        docs = _active_docs()
        author_md = docs["references/author-spec.md"]
        for marker in ("实体名词", "关键数字", "几何", "红叉"):
            self.assertIn(marker, author_md, f"author-spec.md G04 missing positive rule marker `{marker}`")
        self.assertNotIn("check:helpers/check_visual.py", author_md, "G04 must use judgment:, not retired screen-text check")

        style_md = docs["references/style-spec.md"]
        lc_idx = style_md.index("## lifestyle-cult")
        sm_idx = style_md.index("## studio-motion-ui")
        lc_block = style_md[lc_idx:sm_idx]
        self.assertIn("满幅无边框", lc_block, "style-spec.md lifestyle-cult missing frameless full-width footage rule")
        self.assertIn("档案角标保留", style_md, "collage archival corners must remain orthogonal and untouched")
        self.assertIn("图号与刻度角标保留", style_md, "line-art blueprint ticks must remain orthogonal and untouched")

        montage_md = docs["references/montage-route.md"]
        self.assertIn("style-spec.md", montage_md, "montage-route.md must single-source pointer to style-spec.md")
        self.assertNotIn("满幅无边框", montage_md, "montage-route.md must not duplicate style-spec.md lifestyle-cult rule")

        intake_md = docs["references/intake-and-frames.md"]
        for marker in ("assets/frames/", "bgColor", "~/.cache/video-craft/fonts/", "Q_FONT_GLYPH_COVERAGE"):
            self.assertIn(marker, intake_md, f"intake-and-frames.md missing `{marker}`")

        checks_md = docs["references/visual-checks.md"]
        for marker in ("Q_FONT_GLYPH_COVERAGE", "contact_sheet.jpg", "delivery_contact_sheet.jpg", "视觉自检", "sourceHash"):
            self.assertIn(marker, checks_md, f"visual-checks.md missing `{marker}`")
        self.assertNotIn("满幅无边框", checks_md, "visual-checks.md must not duplicate style-spec.md lifestyle-cult rule")
        self.assertNotIn("liveSourceHash", checks_md, "visual-checks.md must refer to live-stage `sourceHash`")

        audio_md = docs["references/captions-and-audio.md"]
        for marker in ("Welch", "--sniff-audit", "--duck-windows", "--duck-ids", "cue_presets", "assets/sfx/manifest.json"):
            self.assertIn(marker, audio_md, f"captions-and-audio.md missing `{marker}`")

        review_md = docs["references/review-and-delivery.md"]
        for marker in ("Q_FONT_GLYPH_COVERAGE", "delivery_contact_sheet.jpg", "bgColor", "按镜局部渲染", "sourceHash"):
            self.assertIn(marker, review_md, f"review-and-delivery.md missing `{marker}`")
        self.assertNotIn("`slices`", review_md, "review-and-delivery.md must not document retired `slices` in media.json")

        remotion_md = docs["references/remotion-engine.md"]
        self.assertNotIn("仅放字体子集", remotion_md, "remotion-engine.md must not recommend subsetted fonts")
        for marker in ("~/.cache/video-craft/fonts/", "contact_sheet.jpg", "delivery_contact_sheet.jpg", "按镜局部渲染"):
            self.assertIn(marker, remotion_md, f"remotion-engine.md missing `{marker}`")

    def test_preferences_spec_lint_gotchas_and_lint_skill_zero_reviews(self) -> None:
        prefs = (ROOT / "references" / "preferences.md").read_text(encoding="utf-8")
        for stale in ("片型 `graphic` / `montage`", "片型 graphic / montage", "只对 graphic 生效", "第 11 步"):
            self.assertNotIn(stale, prefs, f"preferences.md still contains stale token: {stale}")
        spec_lint_src = (ROOT / "helpers" / "_internal" / "spec_lint.py").read_text(encoding="utf-8")
        self.assertNotIn("graphic / montage", spec_lint_src)
        self.assertFalse((ROOT / "GOTCHAS.md").exists(), "GOTCHAS.md 已退役并由正文/参考文档吸收")
        self.assertFalse((ROOT / "references" / "gotchas-index.md").exists(), "references/gotchas-index.md 已退役")
        self.assertIn("storyboard.json", (ROOT / "references" / "visual-grammar.md").read_text(encoding="utf-8"))

        lint_script = ROOT.parents[1] / "06-agent-productivity" / "planning-before-create-skill" / "scripts" / "lint_skill.py"
        proc = subprocess.run([sys.executable, str(lint_script), str(ROOT)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("REVIEW:", proc.stdout + proc.stderr, proc.stdout + proc.stderr)

    def test_evals_cover_v3_capabilities_debreath_sound_design_and_retire_old_modes(self) -> None:
        evals_path = ROOT / "evals" / "evals.json"
        cases = json.loads(evals_path.read_text(encoding="utf-8"))
        blob = "\n".join(
            "\n".join([c.get("prompt", ""), *(c.get("must_do") or [])])
            for c in cases
        )
        full_blob = "\n".join(
            "\n".join([c.get("prompt", ""), *(c.get("must_do") or []), *(c.get("must_not_do") or [])])
            for c in cases
        )
        for marker in (
            "storyboard.json",
            "视觉自检",
            "contact_sheet",
            "Q_FONT_GLYPH_COVERAGE",
            "frame.py",
            "bgColor",
            "podcast-warm",
            "--debreath",
            "--sniff-audit",
            "--duck-windows",
            "sound_design.py",
            "-14.2..-13.4 LUFS",
        ):
            self.assertIn(marker, blob, f"evals.json missing v3.3 marker `{marker}`")
        must_not_blob = "\n".join(
            "\n".join(c.get("must_not_do") or [])
            for c in cases
        )
        for retired in (
            "pure-talking",
            "footage-montage",
            "keyframe-svg",
            "生产模式",
            "三选一",
            "import-svg",
            "StaticSvgReference",
            "活舞台",
            "渲染闸门",
            "审阅闸门",
            "高频防线",
        ):
            self.assertNotIn(retired, blob, f"evals.json active prompt/must_do contains retired `{retired}`")
        for v33_retired in (
            "Look-Dev",
            "look-dev",
            "film.py lookdev",
            "check_screen_text",
            "Q1_FONT_SIZE",
            "Q3_SAFEZONE",
            "Q3_ANCHOR_BOUNDS",
            "recompose_plan",
            "review_slices",
            "verify_av",
            "render_cut",
        ):
            self.assertNotIn(v33_retired, full_blob, f"evals.json still contains retired v3.3 token `{v33_retired}`")
        for anti_regression in (
            "阻塞式样镜",
            "静态源码正则",
            "缺字子集字体",
            "Q_FONT_GLYPH_COVERAGE",
            "contact_sheet.jpg",
            "--sniff-audit",
        ):
            self.assertIn(anti_regression, must_not_blob, f"evals.json must_not_do missing anti-regression `{anti_regression}`")
        run_evals = ROOT / "evals" / "run_evals.py"
        proc = subprocess.run([sys.executable, str(run_evals)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_style_card_v3_terminology_and_no_bare_leading_words(self) -> None:
        docs = _active_docs()
        bare_re = re.compile(r"(?<!Style\s)Leading\s+Words", re.IGNORECASE)
        hits: list[str] = []
        for rel, text in docs.items():
            if bare_re.search(text):
                hits.append(f"{rel}: contains bare `Leading Words` without `Style Leading Words`")
            for legacy_vault_file in ("craft.md", "page.md", "craft_rules_path", "page_rules_path"):
                if legacy_vault_file in text:
                    hits.append(f"{rel}: contains retired Style Vault token `{legacy_vault_file}`")
        self.assertEqual(hits, [], "\n".join(hits))

        for rel in ("SKILL.md", "references/style-spec.md", "references/preferences.md"):
            self.assertIn("风格领词（Style Leading Words）", docs[rel], f"{rel} missing full term `风格领词（Style Leading Words）`")
        self.assertIn("Single High-Contrast Accent", docs["references/style-spec.md"])


if __name__ == "__main__":
    unittest.main()
