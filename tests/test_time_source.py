#!/usr/bin/env python3
"""单一时间源：画面由 timeline.json 驱动，字幕必须跟同一条时间轴。

背景：v1/v2/v3 三条片子的画面时间轴按 ED逐段名义时长、字幕却按渲染实测记录
（逐段向上取整，累计多 0.4–0.8s），交付后字幕尾部超出画面，没有任何检查发现。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import subprocess
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "helpers"))
sys.path.insert(0, str(ROOT / "helpers" / "_internal"))

import _edl  # noqa: E402
import _paths  # noqa: E402
import srt_export  # noqa: E402


class TimelineHelpers(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.edit = Path(self._tmp.name) / "demo" / "edit"
        self.edit.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write_timeline(self, *, end_ms=10_000, source=None):
        path = self.edit / "timeline" / "timeline.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"chapters": [{"steps": [{"startMs": 0, "endMs": end_ms}]}]}
        if source:
            payload["timeSource"] = source
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_timeline_found_in_edit_and_project(self):
        path = self.write_timeline()
        self.assertEqual(_paths.timeline_file(self.edit), path.resolve())
        path.unlink()
        project_timeline = self.edit.parent / "timeline" / "timeline.json"
        project_timeline.parent.mkdir()
        project_timeline.write_text('{"chapters":[]}', encoding="utf-8")
        self.assertEqual(_paths.timeline_file(self.edit), project_timeline.resolve())

    def test_span_and_source(self):
        path = self.write_timeline(end_ms=12_345, source="nominal")
        self.assertEqual(_paths.timeline_span_ms(path), 12345)
        self.assertEqual(_paths.timeline_source(path), "nominal")


class CaptionFollowsPictureTimeline(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.edit = Path(self._tmp.name) / "demo" / "edit"
        self.edit.mkdir(parents=True)
        self.edl = self.edit / "edl.json"
        self.edl.write_text(json.dumps({"ranges": [
            {"start": 0.0, "end": 5.0}, {"start": 5.0, "end": 10.0}]}), encoding="utf-8")
        digest = _edl.edl_digest(self.edl)
        (self.edit / "segment_durations.json").write_text(json.dumps({
            "final": {"durations": [5.2, 5.3], "total_s": 10.5, "edl_sha256": digest},
        }), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def write_timeline(self, end_ms, source):
        path = self.edit / "timeline" / "timeline.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "chapters": [{"steps": [{"startMs": 0, "endMs": end_ms}]}],
            "timeSource": source}), encoding="utf-8")

    def test_nominal_timeline_ignores_render_record(self):
        self.write_timeline(10_000, "nominal")
        durations, source = srt_export._measured_durations(self.edit, self.edl, 2, strict=False)
        self.assertIsNone(durations)
        self.assertIsNone(source)

    def test_measured_timeline_uses_render_record(self):
        self.write_timeline(10_500, "measured")
        durations, source = srt_export._measured_durations(self.edit, self.edl, 2, strict=False)
        self.assertEqual(durations, [5.2, 5.3])
        self.assertEqual(source, "measured")

    def test_drift_guard_reports_two_time_sources(self):
        self.write_timeline(10_000, "nominal")
        self.assertIsNone(srt_export.timeline_drift_message(self.edit, 10.05))
        self.assertIsNone(srt_export.timeline_drift_message(self.edit, 9.0))  # 尾静音正常
        message = srt_export.timeline_drift_message(self.edit, 10.81)
        self.assertIsNotNone(message)
        self.assertIn("不是同一条时间轴", message)

    def test_unmarked_timeline_is_treated_as_nominal(self):
        path = self.edit / "timeline" / "timeline.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"chapters": [{"steps": [{"startMs": 0, "endMs": 10_500}]}]}),
                        encoding="utf-8")
        durations, source = srt_export._measured_durations(self.edit, self.edl, 2, strict=False)
        self.assertIsNone(durations)
        self.assertIsNone(source)

    def test_explicit_measured_upgrade_ignores_old_projected_timeline(self):
        self.write_timeline(10_000, "projected")
        self.assertEqual(srt_export._measured_durations(self.edit, self.edl, 2, True,
                                                       time_source="measured"),
                         ([5.2, 5.3], "measured"))

    def test_measured_label_cannot_fall_back_to_projection(self):
        self.write_timeline(10_000, "measured")
        path = self.edit / "segment_durations.json"
        data = json.loads(path.read_text()); data["final"]["projected"] = True
        path.write_text(json.dumps(data))
        with self.assertRaises(SystemExit):
            srt_export._measured_durations(self.edit, self.edl, 2, True)

    def test_measured_request_refuses_missing_or_weak_evidence(self):
        path = self.edit / "segment_durations.json"
        original = json.loads(path.read_text())
        for change in ({"edl_sha256": "stale"}, {"edl_sha256": None},
                       {"durations": [5.2]}, {"durations": [0, float('nan')]}):
            data = json.loads(json.dumps(original)); data["final"].update(change)
            path.write_text(json.dumps(data))
            with self.subTest(change=change), self.assertRaises(SystemExit):
                srt_export._measured_durations(self.edit, self.edl, 2, True,
                                               time_source="measured")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg/ffprobe")
    def test_cli_projected_to_measured_preserves_reviewed_lines(self):
        self.edl.write_text(json.dumps({"sources": {"A": "/tmp/A.mp4"}, "ranges": [
            {"source": "A", "start": 0, "end": 1}, {"source": "A", "start": 1, "end": 2}]}))
        (self.edit / "transcripts").mkdir()
        (self.edit / "transcripts/A.json").write_text(json.dumps({"words": [
            {"type": "word", "text": "你好", "start": .1, "end": .8},
            {"type": "word", "text": "世界", "start": 1.1, "end": 1.8}]}))
        record = {"projected": {"durations": [1., 1.], "total_s": 2.,
                                "projected": True, "edl_sha256": _edl.edl_digest(self.edl)}}
        duration_file = self.edit / "segment_durations.json"
        duration_file.write_text(json.dumps(record))
        timeline = self.edit / "timeline/timeline.json"
        timeline.parent.mkdir()
        grouping = timeline.parent / "grouping.json"
        grouping.write_text(json.dumps({"chapters": [{"id": "ch", "steps": [
            {"id": "one", "cueIndices": [0]}, {"id": "two", "cueIndices": [1]}]}]}))
        def cli(tool, *args):
            p = subprocess.run([sys.executable, str(ROOT / "helpers" / tool), str(self.edit), *map(str,args)],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        cli("srt_export.py", "--prepare", "--time-source", "projected")
        lines = self.edit / "semantic_lines.txt"; lines.write_text("你好\n\n世界\n")
        cli("srt_export.py", "--lock"); cli("srt_export.py", "--build")
        cli("timeline_derive.py", "--grouping", grouping, "--output-timeline", timeline)
        self.assertEqual(json.loads(timeline.read_text())["timeSource"], "projected")
        measured = []
        for index, length in enumerate((1.1, 1.2)):
            media = self.edit / f"measured-{index}.mp4"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            f"color=c=white:s=64x64:r=10:d={length}", "-c:v", "libx264", str(media)], check=True)
            p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", str(media)], capture_output=True, text=True, check=True)
            measured.append(float(p.stdout))
        record["real"] = {"durations": measured, "total_s": sum(measured), "edl_sha256": _edl.edl_digest(self.edl)}
        duration_file.write_text(json.dumps(record))
        cli("srt_export.py", "--prepare", "--force-prepare", "--time-source", "measured")
        self.assertEqual(lines.read_text(), "你好\n\n世界\n")
        cli("srt_export.py", "--lock"); cli("srt_export.py", "--build")
        words = json.loads((self.edit / "caption_words.json").read_text())
        self.assertEqual(words["timeline_source"], "measured")
        self.assertAlmostEqual(words["segments"][1]["output_start"], 1.1)
        self.assertAlmostEqual(words["total_duration"], 2.3)
        cli("timeline_derive.py", "--grouping", grouping, "--output-timeline", timeline)
        cli("srt_export.py", "--check")
        self.assertEqual(json.loads(timeline.read_text())["measuredTotalMs"], 2300)

    def test_cli_caption_words_stays_valid_after_project_dir_copy(self):
        self.edl.write_text(json.dumps({
            "sources": {"A": "/workspace/creator/v1/A.mp4"},
            "ranges": [{"source": "A", "start": 0, "end": 1}, {"source": "A", "start": 1, "end": 2}],
        }))
        (self.edit / "transcripts").mkdir()
        (self.edit / "transcripts/A.json").write_text(json.dumps({"words": [
            {"type": "word", "text": "你好", "start": .1, "end": .8},
            {"type": "word", "text": "世界", "start": 1.1, "end": 1.8},
        ]}))
        (self.edit / "segment_durations.json").write_text(json.dumps({
            "final": {"durations": [1.0, 1.0], "total_s": 2.0, "edl_sha256": _edl.edl_digest(self.edl)},
        }))
        timeline = self.edit / "timeline/timeline.json"
        timeline.parent.mkdir()
        grouping = timeline.parent / "grouping.json"
        grouping.write_text(json.dumps({"chapters": [{"id": "ch", "steps": [
            {"id": "one", "cueIndices": [0]}, {"id": "two", "cueIndices": [1]}]}]}))

        proc = subprocess.run(
            [sys.executable, str(ROOT / "helpers" / "srt_export.py"), str(self.edit),
             "--prepare", "--time-source", "measured"],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        words_blob = json.loads((self.edit / "caption_words.json").read_text(encoding="utf-8"))
        self.assertEqual(words_blob["edl_sha256"], _edl.edl_digest(self.edl))

        copied = Path(self._tmp.name) / "copied_v2" / "edit"
        shutil.copytree(self.edit, copied)
        (copied / "edl.json").write_text(json.dumps({
            "sources": {"A": "/Volumes/ssd/copied_v2/raw/A.mp4"},
            "ranges": [{"source": "A", "start": 0, "end": 1.0}, {"source": "A", "start": 1.0, "end": 2}],
        }, indent=2) + "\n", encoding="utf-8")
        (copied / "semantic_lines.txt").write_text("你好\n\n世界\n", encoding="utf-8")
        for args in (
            ("srt_export.py", str(copied), "--lock"),
            ("srt_export.py", str(copied), "--build"),
            ("timeline_derive.py", str(copied), "--grouping", str(copied / "timeline/grouping.json"),
             "--output-timeline", str(copied / "timeline/timeline.json")),
        ):
            p = subprocess.run([sys.executable, str(ROOT / "helpers" / args[0]), *args[1:]],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class TimelineWordAnchorsCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.edit = Path(self._tmp.name) / "demo" / "edit"
        self.edit.mkdir(parents=True)
        (self.edit / "caption_words.json").write_text(json.dumps({
            "version": 2,
            "timeline_source": "measured",
            "total_duration": 6.0,
            "segments": [
                {
                    "index": 0, "source": "A", "source_start": 0.0, "source_end": 3.0,
                    "speed": 1.0, "output_start": 0.0, "output_end": 3.0, "word_count": 6,
                },
                {
                    "index": 1, "source": "A", "source_start": 5.0, "source_end": 8.0,
                    "speed": 1.0, "output_start": 3.0, "output_end": 6.0, "word_count": 4,
                },
            ],
            "words": [
                {"segment": 0, "segment_word": 0, "transcript_index": 0, "text": "我们的",
                 "source_start": 0.1, "source_end": 0.4, "out_start": 0.1, "out_end": 0.4},
                {"segment": 0, "segment_word": 1, "transcript_index": 1, "text": "核心",
                 "source_start": 0.5, "source_end": 0.8, "out_start": 0.5, "out_end": 0.8},
                {"segment": 0, "segment_word": 2, "transcript_index": 2, "text": "故事",
                 "source_start": 0.8, "source_end": 1.1, "out_start": 0.8, "out_end": 1.1},
                {"segment": 0, "segment_word": 3, "transcript_index": 3, "text": "线",
                 "source_start": 1.1, "source_end": 1.4, "out_start": 1.1, "out_end": 1.4},
                {"segment": 0, "segment_word": 4, "transcript_index": 4, "text": "叫",
                 "source_start": 1.5, "source_end": 1.7, "out_start": 1.5, "out_end": 1.7},
                {"segment": 0, "segment_word": 5, "transcript_index": 5, "text": "Wayfinder",
                 "source_start": 1.8, "source_end": 2.5, "out_start": 1.8, "out_end": 2.5},
                {"segment": 1, "segment_word": 0, "transcript_index": 10, "text": "告别",
                 "source_start": 5.1, "source_end": 5.5, "out_start": 3.1, "out_end": 3.5},
                {"segment": 1, "segment_word": 1, "transcript_index": 11, "text": "PPT",
                 "source_start": 5.6, "source_end": 5.9, "out_start": 3.6, "out_end": 3.9},
                {"segment": 1, "segment_word": 2, "transcript_index": 12, "text": "-",
                 "source_start": 5.9, "source_end": 5.9, "out_start": 3.9, "out_end": 3.9},
                {"segment": 1, "segment_word": 3, "transcript_index": 13, "text": "Hell",
                 "source_start": 6.0, "source_end": 6.4, "out_start": 4.0, "out_end": 4.4},
            ],
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _run_derive(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "helpers" / "timeline_derive.py"), str(self.edit), *args],
            capture_output=True, text=True,
        )

    def test_find_words_matches_zh_and_en_without_grouping_or_captions(self):
        proc = self._run_derive("--find-words", "核心故事线", "wayfinder", "PPT Hell", "不存在的词")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["fps"], 30.0)
        matches = payload["matches"]
        self.assertEqual(len(matches), 3, matches)

        zh, wf, ppt = matches
        self.assertEqual(zh["query"], "核心故事线")
        self.assertEqual(zh["matchedText"], "核心故事线")
        self.assertAlmostEqual(zh["startSec"], 0.5)
        self.assertAlmostEqual(zh["endSec"], 1.4)
        self.assertEqual(zh["startFrame"], 15)
        self.assertEqual(zh["endFrame"], 42)
        self.assertEqual(zh["segmentIndex"], 0)
        self.assertEqual(zh["segmentIndices"], [0])

        self.assertEqual(wf["query"], "wayfinder")
        self.assertEqual(wf["matchedText"], "Wayfinder")
        self.assertAlmostEqual(wf["startSec"], 1.8)
        self.assertAlmostEqual(wf["endSec"], 2.5)
        self.assertEqual(wf["startFrame"], 54)
        self.assertEqual(wf["endFrame"], 75)
        self.assertEqual(wf["segmentIndex"], 0)
        self.assertEqual(wf["segmentIndices"], [0])

        self.assertEqual(ppt["query"], "PPT Hell")
        self.assertIn("PPT", ppt["matchedText"])
        self.assertIn("Hell", ppt["matchedText"])
        self.assertAlmostEqual(ppt["startSec"], 3.6)
        self.assertAlmostEqual(ppt["endSec"], 4.4)
        self.assertEqual(ppt["startFrame"], 108)
        self.assertEqual(ppt["endFrame"], 132)
        self.assertEqual(ppt["segmentIndex"], 1)
        self.assertEqual(ppt["segmentIndices"], [1])

    def test_find_words_cross_segment_and_cjk_token_boundary_guard(self):
        cross = self._run_derive("--find-words", "Wayfinder 告别")
        self.assertEqual(cross.returncode, 0, cross.stdout + cross.stderr)
        matches = json.loads(cross.stdout)["matches"]
        self.assertEqual(len(matches), 1, matches)
        self.assertEqual(matches[0]["matchedText"], "Wayfinder告别")
        self.assertEqual(matches[0]["segmentIndex"], 0)
        self.assertEqual(matches[0]["segmentIndices"], [0, 1])

        # A multi-character CJK token ("故事线") must not be partially swallowed by "故事".
        blob = json.loads((self.edit / "caption_words.json").read_text(encoding="utf-8"))
        blob["words"] = [
            {"segment": 0, "segment_word": 0, "transcript_index": 0, "text": "核心",
             "source_start": 0.1, "source_end": 0.4, "out_start": 0.1, "out_end": 0.4},
            {"segment": 0, "segment_word": 1, "transcript_index": 1, "text": "故事线",
             "source_start": 0.5, "source_end": 1.0, "out_start": 0.5, "out_end": 1.0},
            {"segment": 0, "segment_word": 2, "transcript_index": 2, "text": "Wayfinder",
             "source_start": 1.1, "source_end": 1.6, "out_start": 1.1, "out_end": 1.6},
        ]
        (self.edit / "caption_words.json").write_text(json.dumps(blob, ensure_ascii=False), encoding="utf-8")
        partial = self._run_derive("--find-words", "故事", "Way", "故事线")
        self.assertEqual(partial.returncode, 0, partial.stdout + partial.stderr)
        p_matches = json.loads(partial.stdout)["matches"]
        self.assertEqual([m["query"] for m in p_matches], ["故事线"])
        self.assertEqual(p_matches[0]["matchedText"], "故事线")
        self.assertEqual(p_matches[0]["segmentIndices"], [0])

    def test_find_words_unmatched_and_custom_fps(self):
        proc_empty = self._run_derive("--find-words", "不存在")
        self.assertEqual(proc_empty.returncode, 0, proc_empty.stdout + proc_empty.stderr)
        self.assertEqual(json.loads(proc_empty.stdout)["matches"], [])

        proc_fps = self._run_derive("--fps", "24", "--find-words", "核心故事线")
        self.assertEqual(proc_fps.returncode, 0, proc_fps.stdout + proc_fps.stderr)
        payload = json.loads(proc_fps.stdout)
        self.assertEqual(payload["fps"], 24.0)
        self.assertEqual(payload["matches"][0]["startFrame"], 12)
        self.assertEqual(payload["matches"][0]["endFrame"], 34)

    def test_export_anchors_stdout_and_file_without_grouping(self):
        proc = self._run_derive("--fps", "25", "--export-anchors")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["fps"], 25.0)
        self.assertEqual(len(payload["segments"]), 2)
        self.assertEqual(payload["segments"][0]["segmentIndex"], 0)
        self.assertAlmostEqual(payload["segments"][0]["startSec"], 0.0)
        self.assertAlmostEqual(payload["segments"][0]["endSec"], 3.0)
        self.assertEqual(payload["segments"][0]["startFrame"], 0)
        self.assertEqual(payload["segments"][0]["endFrame"], 75)

        self.assertEqual(len(payload["words"]), 10)
        wf = payload["words"][5]
        self.assertEqual(wf["text"], "Wayfinder")
        self.assertAlmostEqual(wf["startSec"], 1.8)
        self.assertAlmostEqual(wf["endSec"], 2.5)
        self.assertEqual(wf["startFrame"], 45)
        self.assertEqual(wf["endFrame"], 62)
        self.assertEqual(wf["segmentIndex"], 0)

        out_path = self.edit / "timeline" / "anchors.json"
        proc_file = self._run_derive("--export-anchors", str(out_path))
        self.assertEqual(proc_file.returncode, 0, proc_file.stdout + proc_file.stderr)
        self.assertTrue(out_path.is_file())
        file_payload = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(file_payload["fps"], 30.0)
        self.assertEqual(len(file_payload["words"]), 10)
        self.assertEqual(file_payload["words"][5]["startFrame"], 54)


if __name__ == "__main__":
    unittest.main()
