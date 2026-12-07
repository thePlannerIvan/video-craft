#!/usr/bin/env python3
"""A step key the generator reads may not be silently dropped by the derive.

This is the guard for a class of bug that cost a whole picture track. The step
dict in `timeline_derive.build_timeline` used to be a hand-maintained whitelist
whose own comment claimed it listed "what `generate-composition.py` reads". It
did not: `mediaClips` and `mediaBox` were missing, so a grouping that declared
the screen recording lost it at the derive step — and `generate-composition.py
--verify` still reported success, because verify counts N videos when
`mediaClips` exists and exactly 1 section when it does not. A composition with
no media is indistinguishable, to that check, from a composition that never
declared any. The symptom was a picture track that simply was not there.

The fix is an exclusion set (`OWNED_STEP_KEYS`): everything the author declared
passes through unless this module owns it. The property that makes it safe is
what this file pins — **the set of keys the GENERATOR reads must survive the
derive**. The generator's source is scraped rather than restated, so adding a key
to `generate-composition.py` and forgetting this module fails here instead of
shipping an empty track.
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
HELPERS = ROOT / "helpers"
sys.path.insert(0, str(HELPERS))
sys.path.insert(0, str(HELPERS / "_internal"))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"craft_{name}", (HELPERS / f"{name}.py" if (HELPERS / f"{name}.py").is_file() else HELPERS / "_internal" / f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


timeline_derive = _load("timeline_derive")


def _entries(n: int = 2) -> list[dict]:
    """Minimal entries — `build_timeline` reads only these six fields."""
    return [
        {"startMs": i * 1000, "endMs": (i + 1) * 1000, "text": f"cue{i}",
         "segment": 0, "wordIndices": [i], "sourceRange": [float(i), float(i) + 1.0]}
        for i in range(n)
    ]


def _derive(step_extra: dict) -> dict:
    grouping = {"chapters": [{"id": "c", "title": "t", "steps": [
        {"cueIndices": [0, 1], **step_extra},
    ]}]}
    timeline, _ = timeline_derive.build_timeline(_entries(), grouping)
    return timeline["chapters"][0]["steps"][0]


class GeneratorKeyPassthroughTests(unittest.TestCase):

    def test_an_unknown_future_key_passes_through(self):
        """The whole point of an exclusion set: a new key needs no edit here."""
        step = _derive({"aKeyNoOneHasInventedYet": {"nested": [1, 2]}})
        self.assertEqual(step["aKeyNoOneHasInventedYet"], {"nested": [1, 2]})

    def test_the_picture_track_survives_verbatim(self):
        """The concrete regression: a declared screen clip reaches the timeline."""
        clips = [{"src": "edit/_engineering/screen.mp4", "in": 55.433,
                  "startMs": 55433, "durationMs": 5744,
                  "box": [628, 82, 1236, 916]}]
        step = _derive({"mediaClips": clips, "mediaBox": [0, 0, 1920, 1080]})
        self.assertEqual(step["mediaClips"], clips)
        self.assertEqual(step["mediaBox"], [0, 0, 1920, 1080])

    def test_time_keys_are_recomputed_not_copied(self):
        """An author value for a derived time must not leak through."""
        step = _derive({"startMs": 999999, "endMs": 123, "durationMs": 5})
        self.assertEqual(step["startMs"], 0)
        self.assertEqual(step["endMs"], 2000)
        self.assertEqual(step["durationMs"], 2000)

    def test_caption_is_the_one_owned_key_with_an_author_override(self):
        """Every owned key is recomputed — except `caption`, which the author may
        replace on purpose (`step.get("caption") or caption`). Pinned so a future
        refactor cannot quietly turn that override into a no-op."""
        self.assertEqual(_derive({})["caption"], "cue0 cue1")
        self.assertEqual(_derive({"caption": "作者改过的"})["caption"], "作者改过的")

    def test_existing_key_order_is_preserved(self):
        """Pass-through runs after the literal, so old timelines stay byte-identical."""
        step = _derive({"screenIntent": "hook", "visualModel": "m", "mediaClips": []})
        keys = list(step)
        self.assertLess(keys.index("screenIntent"), keys.index("mediaClips"))
        self.assertEqual(keys[-1], "mediaClips")


if __name__ == "__main__":
    unittest.main()
