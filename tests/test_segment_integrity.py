"""A segment that did not survive extraction must not reach the film.

The reported failure: ffmpeg exited 0 having written a 48-byte segment
(`moov atom not found`). The concat skipped it, the film came out 80.000s
against a nominal 84.000s, and `segment_durations.json` recorded 80.0 as if it
had been measured — so `check_edl` and `verify_av` both passed. The cache-hit
path read each segment back; the freshly-extracted path did not.

Three behaviours, all here:

① read back every segment, cached or fresh;
② re-extract once, then fail naming the segment index and its file;
③ refuse to write `segment_durations.json` when the total does not match the EDL.

The torn file is real (48 zero bytes), and a real ffmpeg extracts the good one —
a mocked probe would not have caught the original bug.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import render as r

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
GRID = 30.0


def run(cmd: list) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not on PATH")
class SegmentIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # Retry backoff is real time; the tests assert the contract, not the wait.
        self._delay = r.SEGMENT_RETRY_DELAY_S
        r.SEGMENT_RETRY_DELAY_S = 0.0
        self.addCleanup(setattr, r, "SEGMENT_RETRY_DELAY_S", self._delay)
        self.root = Path(self._tmp.name)
        self.edit = self.root / "edit"
        self.edit.mkdir()
        self.source = self.root / "src.mp4"
        run(["ffmpeg", "-y",
             "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=4",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
             "-c:a", "pcm_s16le", "-shortest", str(self.source)])

    def edl(self, *, seconds: float, count: int = 1) -> dict:
        return {
            "version": 1,
            "sources": {"S1": str(self.source)},
            "ranges": [{"source": "S1", "start": 0.0, "end": seconds}
                       for _ in range(count)],
            "grade": "none",
        }

    def extract(self, edl: dict, tag: str = "t"):
        edl_path = self.edit / f"edl-{tag}.json"
        edl_path.write_text(json.dumps(edl), encoding="utf-8")
        return r.extract_all_segments(edl, self.edit, preview=False, clips_tag=tag,
                                      use_cache=True, edl_path=edl_path)

    def torn(self, out_path: Path) -> None:
        """The exact artifact from the report: 48 zero bytes."""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"\x00" * 48)

    def patch_extract(self, behaviour):
        """Replace extract_segment. `behaviour(real, out_path)` decides what happens."""
        calls: list = []
        original = r.extract_segment

        def wrapper(source, start, duration, grade_filter, out_path, **kwargs):
            calls.append(out_path)

            def real():
                return original(source, start, duration, grade_filter, out_path, **kwargs)

            return behaviour(real, out_path)

        r.extract_segment = wrapper
        self.addCleanup(setattr, r, "extract_segment", original)
        return calls

    # ① a torn segment is never accepted -------------------------------------

    def test_a_torn_segment_is_re_extracted_and_the_film_is_complete(self):
        def behaviour(real, out_path):
            if len(log) == 1:
                self.torn(out_path)
                return 0.0
            return real()

        log = self.patch_extract(behaviour)
        paths, vts = self.extract(self.edl(seconds=1.0))

        self.assertEqual(len(log), 2, "the torn segment was not re-extracted")
        self.assertEqual(len(paths), 1)
        self.assertAlmostEqual(vts[0], 1.0, places=2)
        # the recorded timeline matches the file that is actually on disk
        recorded = json.loads((self.edit / "segment_durations.json").read_text())
        self.assertAlmostEqual(recorded["t"]["total_s"], vts[0], places=6)

    def test_a_segment_that_stays_torn_fails_naming_index_and_path(self):
        log = self.patch_extract(lambda real, out_path: (self.torn(out_path), 0.0)[1])

        with self.assertRaises(r.SegmentError) as caught:
            self.extract(self.edl(seconds=1.0))

        message = str(caught.exception)
        self.assertIn("[00]", message, message)
        self.assertIn("seg_00_S1.mp4", message, message)
        # GOTCHA #5: cloud-synced folders stall the muxer intermittently, so a
        # segment gets 4 tries with backoff before the render gives up.
        self.assertIn("after 4 attempts", message, message)
        self.assertEqual(len(log), 4, "it must retry four times before failing")
        self.assertFalse((self.edit / "segment_durations.json").exists(),
                         "a failed render must not record a timeline")

    def test_an_unreadable_segment_is_rejected(self):
        target = self.root / "junk.mp4"
        target.write_bytes(b"\x00" * 48)
        with self.assertRaises(r.SegmentError) as caught:
            r.check_segment(target, 1.0, GRID)
        self.assertIn("not a readable segment", str(caught.exception))

    def test_a_segment_of_the_wrong_length_is_rejected(self):
        short = self.root / "short.mp4"
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=0.3",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
             "-c:a", "pcm_s16le", "-shortest", str(short)])
        with self.assertRaises(r.SegmentError) as caught:
            r.check_segment(short, 2.0, GRID)
        self.assertIn("was requested", str(caught.exception))

    def test_a_good_segment_passes_read_back(self):
        log = self.patch_extract(lambda real, out_path: real())
        paths, vts = self.extract(self.edl(seconds=1.0))
        self.assertEqual(len(log), 1)
        self.assertAlmostEqual(r.check_segment(paths[0], 1.0, GRID), vts[0], places=6)

    def test_a_second_run_reuses_the_cache_without_re_extracting(self):
        self.patch_extract(lambda real, out_path: real())
        self.extract(self.edl(seconds=1.0))
        log = self.patch_extract(
            lambda real, out_path: self.fail("a valid cached segment must not be re-extracted"))
        paths, vts = self.extract(self.edl(seconds=1.0))
        self.assertEqual(log, [])
        self.assertEqual(len(paths), 1)

    # ③ the total is asserted before anything is written ----------------------

    def test_the_real_80_against_84_case_is_refused(self):
        ranges = [{"source": "S1", "start": 0.0, "end": 8.4} for _ in range(10)]
        with self.assertRaises(r.SegmentError) as caught:
            r.check_total_duration([8.0] * 10, ranges, GRID)
        message = str(caught.exception)
        self.assertIn("80.000s", message)
        self.assertIn("84.000s", message)

    def test_one_frame_per_segment_of_drift_is_allowed(self):
        ranges = [{"source": "S1", "start": 0.0, "end": 8.4} for _ in range(10)]
        self.assertAlmostEqual(r.check_total_duration([8.42] * 10, ranges, GRID),
                               84.2, places=6)

    def test_the_total_is_checked_before_the_timeline_is_written(self):
        seen = {}

        def guard(durations, ranges, grid):
            seen["called"] = True
            raise r.SegmentError("total guard tripped (test)")

        original = r.check_total_duration
        r.check_total_duration = guard
        self.addCleanup(setattr, r, "check_total_duration", original)
        self.patch_extract(lambda real, out_path: real())

        with self.assertRaises(r.SegmentError):
            self.extract(self.edl(seconds=1.0))
        self.assertTrue(seen.get("called"), "the total guard never ran")
        self.assertFalse((self.edit / "segment_durations.json").exists())

    # ④ media engine: probe cache, HW encode fallback, concurrent isolated cache & 1s-GOP black copy ---

    def test_probe_cache_memory_and_isolated_disk_invalidation(self):
        from unittest.mock import patch
        import _media_engine
        import _probe

        cache_root = self.edit / "_engineering" / ".cache"
        _media_engine.probe_cache_clear()

        with patch.object(_media_engine, "run_ffprobe_json", wraps=_media_engine.run_ffprobe_json) as spy:
            info1 = _probe.probe_media(self.source, cache_root=cache_root)
            self.assertTrue(info1["exists"])
            self.assertAlmostEqual(info1["duration"], 4.0, delta=0.1)
            self.assertEqual(spy.call_count, 1)

            # Second call hits in-memory LRU
            info2 = _probe.probe_media(self.source, cache_root=cache_root)
            self.assertEqual(info2, info1)
            self.assertEqual(spy.call_count, 1)

            # Clear in-memory LRU -> third call hits isolated disk cache under _engineering/.cache/probe/
            _media_engine.probe_cache_clear()
            probe_files = list((cache_root / "probe").glob("*.json"))
            self.assertTrue(probe_files, "Expected isolated disk probe cache file")
            info3 = _probe.probe_media(self.source, cache_root=cache_root)
            self.assertEqual(info3, info1)
            self.assertEqual(spy.call_count, 1)

            # Mutating source file invalidates cache and re-probes new duration
            run(["ffmpeg", "-y",
                 "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=2",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                 "-c:a", "pcm_s16le", "-shortest", str(self.source)])
            info4 = _probe.probe_media(self.source, cache_root=cache_root)
            self.assertAlmostEqual(info4["duration"], 2.0, delta=0.1)
            self.assertEqual(spy.call_count, 2)

        # Never pollute project root
        self.assertFalse((self.root / "probe").exists())

    def test_hw_encode_preview_uses_videotoolbox_without_crf_and_falls_back_to_libx264(self):
        import _media_engine
        import _probe

        hw_args = _media_engine.build_video_encode_args(mode="preview", use_hw=True)
        self.assertIn("h264_videotoolbox", hw_args)
        self.assertIn("-q:v", hw_args)
        self.assertIn("-pix_fmt", hw_args)
        self.assertIn("yuv420p", hw_args)
        self.assertNotIn("-crf", hw_args)

        sw_args = _media_engine.build_video_encode_args(mode="final", use_hw=False)
        self.assertIn("libx264", sw_args)
        self.assertIn("-crf", sw_args)

        # Simulate HW failure -> automatic fallback to libx264 produces valid MP4
        out_fb = self.root / "fallback_preview.mp4"
        seen_cmds: list[list[str]] = []
        real_run = subprocess.run

        def flaky_hw_runner(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            if "h264_videotoolbox" in cmd:
                return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"vt unavailable")
            return real_run(cmd, **kwargs)

        with patch.object(_media_engine, "has_videotoolbox_h264", return_value=True):
            proc, used_codec = _media_engine.run_ffmpeg_encode(
                lambda enc_args: [
                    "ffmpeg", "-y", "-v", "error", "-i", str(self.source), "-t", "0.5",
                    *enc_args, "-an", str(out_fb),
                ],
                out_fb,
                mode="preview",
                runner=flaky_hw_runner,
            )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(used_codec, "libx264")
        self.assertEqual(len(seen_cmds), 2)
        self.assertIn("h264_videotoolbox", seen_cmds[0])
        self.assertIn("libx264", seen_cmds[1])
        self.assertTrue(_probe.probe_video(out_fb)["has_video"])

        # Real HW encode check when supported on host
        if _media_engine.has_videotoolbox_h264():
            out_hw = self.root / "hw_preview.mp4"
            proc_hw, used_hw = _media_engine.run_ffmpeg_encode(
                lambda enc_args: [
                    "ffmpeg", "-y", "-v", "error", "-i", str(self.source), "-t", "0.5",
                    *enc_args, "-an", str(out_hw),
                ],
                out_hw,
                mode="preview",
            )
            self.assertEqual(proc_hw.returncode, 0)
            self.assertEqual(used_hw, "h264_videotoolbox")
            self.assertTrue(_probe.probe_video(out_hw)["has_video"])

    def test_encode_profile_and_thread_safe_lru(self):
        import _media_engine

        prof = _media_engine.EncodeProfile(mode="preview", crf="18", preset="medium", tune="stillimage")
        self.assertTrue(prof.hw_eligible)
        sw = _media_engine.build_video_encode_args(profile=prof, use_hw=False)
        self.assertEqual(sw[:6], ["-c:v", "libx264", "-preset", "medium", "-crf", "18"])
        self.assertIn("-tune", sw)

        final_prof = _media_engine.EncodeProfile(mode="final")
        self.assertFalse(final_prof.hw_eligible)

        lru = _media_engine.ThreadSafeLRU(max_items=2)
        lru.put("a", 1)
        lru.put("b", 2)
        self.assertEqual(lru.get("a"), 1)
        lru.put("c", 3)
        self.assertIsNone(lru.get("b"))
        self.assertEqual(lru.get("a"), 1)
        self.assertEqual(lru.get("c"), 3)
        sig = _media_engine.file_signature(self.source)
        self.assertEqual(sig[0], str(self.source.resolve()))
        self.assertGreater(sig[2], 0)

    def test_concurrent_segment_extraction_isolated_cache_and_black_template_copy(self):
        cache_root = self.edit / "_engineering" / ".cache"
        edl_4 = {
            "version": 1,
            "sources": {"S1": str(self.source)},
            "ranges": [
                {"source": "S1", "start": 0.0, "end": 0.6},
                {"source": "S1", "start": 0.8, "end": 1.4},
                {"source": "S1", "start": 1.6, "end": 2.2},
                {"source": "S1", "start": 2.4, "end": 3.0},
            ],
            "grade": "none",
        }
        edl_path = self.edit / "edl-4.json"
        edl_path.write_text(json.dumps(edl_4), encoding="utf-8")

        paths1, vts1 = r.extract_all_segments(
            edl_4, self.edit, preview=True, clips_tag="p1", use_cache=True, edl_path=edl_path,
        )
        self.assertEqual(len(paths1), 4)
        self.assertAlmostEqual(sum(vts1), 2.4, delta=0.15)
        cached_segs = list((cache_root / "segments").glob("*/segment.mp4"))
        self.assertEqual(len(cached_segs), 4)

        # Render under a new clips_tag="p2": must hit isolated _engineering/.cache/segments without re-extracting
        with patch.object(
            r, "extract_segment", side_effect=lambda *a, **kw: self.fail("expected isolated segment cache hit"),
        ):
            paths2, vts2 = r.extract_all_segments(
                edl_4, self.edit, preview=True, clips_tag="p2", use_cache=True, edl_path=edl_path,
            )
        self.assertEqual(len(paths2), 4)
        self.assertEqual([round(v, 3) for v in vts2], [round(v, 3) for v in vts1])

        # Deleting isolated cache is safe and rebuilds cleanly
        shutil.rmtree(cache_root)
        shutil.rmtree(self.edit / "clips_p2")
        paths3, _ = r.extract_all_segments(
            edl_4, self.edit, preview=True, clips_tag="p2", use_cache=True, edl_path=edl_path,
        )
        self.assertEqual(len(paths3), 4)
        self.assertTrue(list((cache_root / "segments").glob("*/segment.mp4")))

        # Audio-only narration bed uses cached 1s-GOP black template and stream-copy
        audio_src = self.root / "bed.wav"
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=2.0",
             "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(audio_src)])
        bed_edl = {
            "version": 1,
            "fps": "30",
            "canvas": [640, 360],
            "sources": {"A": str(audio_src)},
            "ranges": [
                {"source": "A", "start": 0.0, "end": 0.8},
                {"source": "A", "start": 1.0, "end": 1.8},
            ],
        }
        bed_edl_path = self.edit / "edl-bed.json"
        bed_edl_path.write_text(json.dumps(bed_edl), encoding="utf-8")
        bed_paths, bed_vts = r.extract_all_segments(
            bed_edl, self.edit, preview=False, clips_tag="bed", use_cache=True, edl_path=bed_edl_path,
        )
        self.assertEqual(len(bed_paths), 2)
        self.assertAlmostEqual(sum(bed_vts), 1.6, delta=0.1)
        self.assertTrue(list((cache_root / "templates").glob("solid_*.mp4")))


if __name__ == "__main__":
    unittest.main()
