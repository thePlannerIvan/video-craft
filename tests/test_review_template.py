#!/usr/bin/env python3
"""The review-page template's static guardrail, wired into the default test run."""
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

HELPERS = Path(__file__).resolve().parents[1] / "helpers"
CHECKER = HELPERS / "_internal" / "check_review_template.py"

spec = importlib.util.spec_from_file_location("check_review_template", CHECKER)
check_review_template = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_review_template)


class ReviewTemplateGuardrailTest(unittest.TestCase):
    def test_template_is_clean(self):
        report = check_review_template.check_template(check_review_template.DEFAULT_TEMPLATE)
        if report["failed"]:
            lines = []
            for r in report["checks"]:
                for f in r["findings"]:
                    lines.append(f"  [{r['code']}] {f}")
            self.fail(f"{report['failed']} 类静态缺陷留在审阅页模板里：\n" + "\n".join(lines))

    def test_checks_are_not_vacuous(self):
        """每条检查都必须能在「缺陷被打回来」的副本上响起来。"""
        proc = subprocess.run([sys.executable, str(CHECKER), "--prove"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0,
                         f"有检查是空洞的（永远不会失败）：\n{proc.stdout}\n{proc.stderr}")

    def test_every_check_has_a_proof(self):
        """新增检查必须同时给一份自证，否则它可能只是永远绿的一行。"""
        codes = {code for code, _t, _fn in check_review_template.CHECKS}
        proofs = set(check_review_template.PROOFS)
        self.assertEqual(codes, proofs,
                         f"没有自证的检查：{codes - proofs}；"
                         f"没有对应检查的自证：{proofs - codes}")

    def test_s9_and_s10_catch_d1_leak_radii_and_jargon(self):
        """S9/S10 必须拦住 D1 混账、违规圆角/字号、已下线控件和工程术语，但不误伤注释。"""
        clean = check_review_template.DEFAULT_TEMPLATE.read_text(encoding="utf-8")
        checks = dict((c, fn) for c, _t, fn in check_review_template.CHECKS)

        with_comment = clean.replace(
            "</body>",
            "<!-- #view-verbatim-btn live_stage.py composition Remotion -->\n</body>",
            1,
        )
        self.assertEqual(checks["S10"](with_comment), [])

        bad_s10 = [
            '<button type="button" id="view-verbatim-btn">逐字剪辑</button>',
            '<div id="svg-stage-wrap" hidden></div>',
            '<div id="density-panel" hidden></div>',
            '<select id="fb-type"><option value="visual">画面</option></select>',
            '<script>const msg1 = "请先跑 live_stage.py";</script>',
            '<script>const msg2 = "没有可播的活 composition";</script>',
            '<script>const msg3 = "Remotion 引擎未启动";</script>',
            '<style>.bad-pill { border-radius: 999px; }</style>',
            '<style>.bad-font { font-size: 13.5px; }</style>',
        ]
        for snippet in bad_s10:
            with self.subTest(snippet=snippet):
                mutated = clean.replace("</body>", f"{snippet}\n</body>", 1)
                self.assertTrue(checks["S10"](mutated), f"S10 未拦住回归片段：{snippet}")

        bad_d1 = clean.replace(
            "</body>",
            '<script>records.push({ kind: "browser-approval" });</script>\n</body>',
            1,
        )
        self.assertTrue(checks["S9"](bad_d1), "S9 未拦住向 records[] 写入 browser-approval")


if __name__ == "__main__":
    unittest.main()
