"""Zero-dependency property testing engine, ddmin shrinker, and structured domain generators.

Designed for Python 3.9+ stdlib (with optional numpy support for audio generators and
optional hypothesis detection without ever requiring external packages).
"""
from __future__ import annotations

from fractions import Fraction
import math
import os
import random
from typing import Any, Callable, Sequence, TypeVar

try:  # Optional compatibility hook; never required.
    import hypothesis as _hypothesis  # type: ignore[import-not-found]
    HAS_HYPOTHESIS = True
except ImportError:
    _hypothesis = None
    HAS_HYPOTHESIS = False

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

T = TypeVar("T")
Gen = Callable[[random.Random], T]

DEFAULT_SEED = 20261206


class PropertyFailure(AssertionError):
    """Raised when a property check fails, carrying seed and shrunk counterexample."""

    def __init__(
        self,
        message: str,
        *,
        seed: int,
        initial: Any,
        shrunk: Any,
        iteration: int,
    ) -> None:
        super().__init__(message)
        self.seed = seed
        self.initial = initial
        self.shrunk = shrunk
        self.iteration = iteration


def resolve_seed(seed: int | None = None) -> int:
    """Resolve deterministic seed from explicit argument, PROP_SEED env, or DEFAULT_SEED."""
    if seed is not None:
        return int(seed)
    env_seed = os.environ.get("PROP_SEED", "").strip()
    if env_seed:
        try:
            return int(env_seed)
        except ValueError:
            return abs(hash(env_seed)) % (2**31 - 1)
    return DEFAULT_SEED


def make_rng(seed: int | None = None) -> random.Random:
    """Create a deterministic PRNG seeded via resolve_seed()."""
    return random.Random(resolve_seed(seed))


# ── Primitive & Combinator Generators ─────────────────────────────────────────

def just(value: T) -> Gen[T]:
    return lambda _rng: value


def booleans() -> Gen[bool]:
    return lambda rng: bool(rng.getrandbits(1))


def integers(lo: int, hi: int) -> Gen[int]:
    if hi < lo:
        raise ValueError(f"Invalid integer bounds [{lo}, {hi}]")
    return lambda rng: rng.randint(lo, hi)


def floats(lo: float, hi: float, *, decimals: int | None = 4) -> Gen[float]:
    if hi < lo:
        raise ValueError(f"Invalid float bounds [{lo}, {hi}]")

    def _gen(rng: random.Random) -> float:
        val = rng.uniform(lo, hi)
        return round(val, decimals) if decimals is not None else val

    return _gen


def sampled_from(choices: Sequence[T]) -> Gen[T]:
    if not choices:
        raise ValueError("sampled_from requires a non-empty sequence")
    seq = list(choices)
    return lambda rng: rng.choice(seq)


def text(
    alphabet: str = "abcdefghijklmnopqrstuvwxyz0123456789中文测试",
    *,
    min_size: int = 0,
    max_size: int = 12,
) -> Gen[str]:
    if not alphabet:
        raise ValueError("alphabet must be non-empty")

    def _gen(rng: random.Random) -> str:
        n = rng.randint(min_size, max_size)
        return "".join(rng.choice(alphabet) for _ in range(n))

    return _gen


def lists(elem_gen: Gen[T], *, min_size: int = 0, max_size: int = 10) -> Gen[list[T]]:
    def _gen(rng: random.Random) -> list[T]:
        n = rng.randint(min_size, max_size)
        return [elem_gen(rng) for _ in range(n)]

    return _gen


def tuples(*gens: Gen[Any]) -> Gen[tuple[Any, ...]]:
    return lambda rng: tuple(g(rng) for g in gens)


def fixed_dict(mapping: dict[str, Gen[Any]]) -> Gen[dict[str, Any]]:
    items = list(mapping.items())
    return lambda rng: {k: g(rng) for k, g in items}


def one_of(*gens: Gen[Any]) -> Gen[Any]:
    if not gens:
        raise ValueError("one_of requires at least one generator")
    return lambda rng: rng.choice(gens)(rng)


def mapped(gen: Gen[Any], fn: Callable[[Any], T]) -> Gen[T]:
    return lambda rng: fn(gen(rng))


# ── Delta / ddmin Shrinking Engine ────────────────────────────────────────────

def ddmin_sequence(
    seq: Sequence[T],
    still_fails: Callable[[list[T]], bool],
    *,
    min_len: int = 0,
    budget: list[int] | None = None,
) -> list[T]:
    """Minimise a sequence using Zeller-Hildebrandt delta debugging (ddmin)."""
    current = list(seq)
    if len(current) <= min_len:
        return current
    n = 2
    while len(current) > min_len:
        if budget is not None and budget[0] <= 0:
            break
        chunk_size = max(1, (len(current) + n - 1) // n)
        reduced = False
        # Try single chunks first when n > 2
        if n > 2:
            for start in range(0, len(current), chunk_size):
                if budget is not None and budget[0] <= 0:
                    break
                cand = current[start : start + chunk_size]
                if len(cand) >= min_len and len(cand) < len(current):
                    if budget is not None:
                        budget[0] -= 1
                    if still_fails(cand):
                        current = cand
                        n = 2
                        reduced = True
                        break
        if reduced:
            continue
        # Try removing each chunk (complement)
        for start in range(0, len(current), chunk_size):
            if budget is not None and budget[0] <= 0:
                break
            cand = current[:start] + current[start + chunk_size :]
            if len(cand) >= min_len and len(cand) < len(current):
                if budget is not None:
                    budget[0] -= 1
                if still_fails(cand):
                    current = cand
                    n = max(2, n - 1)
                    reduced = True
                    break
        if reduced:
            continue
        if n >= len(current):
            break
        n = min(len(current), n * 2)
    return current


def _shrink_int(val: int, still_fails: Callable[[int], bool], budget: list[int]) -> int:
    if val == 0:
        return 0
    # Try 0 immediately
    if budget[0] > 0:
        budget[0] -= 1
        if still_fails(0):
            return 0
    lo, hi = 0, val
    # Binary search between 0 and val (works for positive and negative)
    while abs(hi - lo) > 1 and budget[0] > 0:
        mid = lo + (hi - lo) // 2 if hi > lo else lo - (lo - hi) // 2
        if mid == lo or mid == hi:
            break
        budget[0] -= 1
        if still_fails(mid):
            hi = mid
        else:
            lo = mid
    # Check one step closer to 0
    step = -1 if hi > 0 else 1
    if abs(hi) > 0 and budget[0] > 0:
        cand = hi + step
        if (hi > 0 and cand >= 0) or (hi < 0 and cand <= 0):
            budget[0] -= 1
            if still_fails(cand):
                hi = cand
    return hi


def _shrink_float(val: float, still_fails: Callable[[float], bool], budget: list[int]) -> float:
    if not math.isfinite(val) or val == 0.0:
        return val
    for cand in (0.0, round(val, 2), round(val, 1), float(int(val))):
        if cand != val and abs(cand) < abs(val) and budget[0] > 0:
            budget[0] -= 1
            if still_fails(cand):
                val = cand
    # Halving toward 0
    for _ in range(8):
        if budget[0] <= 0 or abs(val) < 1e-4:
            break
        cand = round(val / 2.0, 4)
        if cand == val:
            break
        budget[0] -= 1
        if still_fails(cand):
            val = cand
        else:
            break
    return val


def _shrink_with_budget(
    val: Any,
    still_fails: Callable[[Any], bool],
    budget: list[int],
) -> Any:
    if budget[0] <= 0:
        return val
    if isinstance(val, bool):
        if val and budget[0] > 0:
            budget[0] -= 1
            if still_fails(False):
                return False
        return val
    if isinstance(val, int):
        return _shrink_int(val, still_fails, budget)
    if isinstance(val, float):
        return _shrink_float(val, still_fails, budget)
    if isinstance(val, str):
        chars = ddmin_sequence(list(val), lambda cs: still_fails("".join(cs)), budget=budget)
        return "".join(chars)
    if isinstance(val, list):
        cur = ddmin_sequence(val, still_fails, budget=budget)
        for i in range(len(cur)):
            if budget[0] <= 0:
                break
            idx = i

            def _elem_fails(new_el: Any, *, _cur: list[Any] = cur, _idx: int = idx) -> bool:
                cand = list(_cur)
                cand[_idx] = new_el
                return still_fails(cand)

            cur[i] = _shrink_with_budget(cur[i], _elem_fails, budget)
        return cur
    if isinstance(val, tuple):
        cur_list = list(val)
        for i in range(len(cur_list)):
            if budget[0] <= 0:
                break
            idx = i

            def _tup_fails(new_el: Any, *, _cur: list[Any] = cur_list, _idx: int = idx) -> bool:
                cand = list(_cur)
                cand[_idx] = new_el
                return still_fails(tuple(cand))

            cur_list[i] = _shrink_with_budget(cur_list[i], _tup_fails, budget)
        return tuple(cur_list)
    if isinstance(val, dict):
        cur_dict = dict(val)
        keys = list(cur_dict.keys())

        def _keys_fail(kept_keys: list[Any]) -> bool:
            cand = {k: cur_dict[k] for k in kept_keys}
            return still_fails(cand)

        kept = ddmin_sequence(keys, _keys_fail, budget=budget)
        cur_dict = {k: cur_dict[k] for k in kept}
        for k in list(cur_dict.keys()):
            if budget[0] <= 0:
                break
            key = k

            def _val_fails(new_v: Any, *, _d: dict[str, Any] = cur_dict, _k: str = key) -> bool:
                cand = dict(_d)
                cand[_k] = new_v
                return still_fails(cand)

            cur_dict[k] = _shrink_with_budget(cur_dict[k], _val_fails, budget)
        return cur_dict
    return val


def shrink_value(
    value: Any,
    still_fails: Callable[[Any], bool],
    *,
    max_steps: int = 400,
) -> Any:
    """Shrink a failing value toward a minimal counterexample using ddmin + type-directed shrink."""
    budget = [max_steps]
    return _shrink_with_budget(value, still_fails, budget)


def _format_sample(val: Any, limit: int = 260) -> str:
    rep = repr(val)
    if len(rep) > limit:
        return rep[: limit - 3] + "..."
    return rep


def forall(
    gen: Gen[T],
    predicate: Callable[[T], Any],
    *,
    examples: int = 60,
    seed: int | None = None,
    name: str | None = None,
    max_shrink_steps: int = 400,
) -> None:
    """Run `examples` property checks and shrink the first failing sample."""
    used_seed = resolve_seed(seed)
    rng = random.Random(used_seed)
    label = name or getattr(predicate, "__name__", "property")

    for idx in range(examples):
        sample = gen(rng)
        failure_exc: BaseException | None = None
        try:
            res = predicate(sample)
            if res is False:
                failure_exc = AssertionError(f"predicate {label} returned False")
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            failure_exc = exc

        if failure_exc is None:
            continue

        def _still_fails(cand: Any) -> bool:
            try:
                res = predicate(cand)
                return res is False and isinstance(failure_exc, AssertionError)
            except BaseException as exc:  # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                return isinstance(exc, type(failure_exc))

        shrunk = shrink_value(sample, _still_fails, max_steps=max_shrink_steps)
        shrunk_err = ""
        try:
            res2 = predicate(shrunk)
            if res2 is False:
                shrunk_err = "predicate returned False"
        except BaseException as exc2:  # noqa: BLE001
            shrunk_err = f"{type(exc2).__name__}: {exc2}"

        msg = (
            f"Property '{label}' failed on iteration {idx + 1}/{examples} "
            f"(reproduce with PROP_SEED={used_seed})\n"
            f"  Shrunk counterexample: {_format_sample(shrunk)}\n"
            f"  Initial sample:        {_format_sample(sample)}\n"
            f"  Failure:               {shrunk_err or failure_exc}"
        )
        raise PropertyFailure(
            msg,
            seed=used_seed,
            initial=sample,
            shrunk=shrunk,
            iteration=idx + 1,
        ) from failure_exc


# ── Structured Domain Generators ──────────────────────────────────────────────

def gen_rational_fps() -> Gen[Fraction]:
    choices = (
        Fraction(24),
        Fraction(25),
        Fraction(30),
        Fraction(50),
        Fraction(60),
        Fraction(24000, 1001),
        Fraction(30000, 1001),
        Fraction(60000, 1001),
    )
    return sampled_from(choices)


def gen_time_ms(lo: int = 0, hi: int = 3_600_000) -> Gen[int]:
    return integers(lo, hi)


def gen_word_list(*, min_words: int = 3, max_words: int = 12) -> Gen[list[dict[str, Any]]]:
    vocab = ("我们", "系统", "设计", "视频", "模型", "AI", "v3", "协作", "协议", "画框", "，", "。", "！")

    def _gen(rng: random.Random) -> list[dict[str, Any]]:
        n = rng.randint(min_words, max_words)
        t = round(rng.uniform(0.05, 0.5), 3)
        out: list[dict[str, Any]] = []
        for idx in range(n):
            txt = rng.choice(vocab)
            if idx == 0 and txt in ("，", "。", "！"):
                txt = "我们"
            if txt in ("，", "。", "！") and rng.random() < 0.4:
                # Occasional zero-duration punctuation token (Scribe style)
                out.append({"type": "word", "text": txt, "start": round(t, 3), "end": round(t, 3)})
                t += round(rng.uniform(0.02, 0.25), 3)
            else:
                dur = round(rng.uniform(0.12, 0.55), 3)
                out.append({
                    "type": "word",
                    "text": txt,
                    "start": round(t, 3),
                    "end": round(t + dur, 3),
                })
                t += dur + round(rng.uniform(0.0, 0.35), 3)
        return out

    return _gen


def gen_edl(*, min_ranges: int = 1, max_ranges: int = 5) -> Gen[dict[str, Any]]:
    sources_pool = ("MAIN", "CAM_B", "BROLL")
    edges = ("pause-cut", "word-splice")

    def _gen(rng: random.Random) -> dict[str, Any]:
        n = rng.randint(min_ranges, max_ranges)
        used_sources: dict[str, str] = {}
        cursors: dict[str, float] = {}
        ranges: list[dict[str, Any]] = []
        for idx in range(n):
            src = rng.choice(sources_pool)
            used_sources[src] = f"/media/{rng.choice(['dir_a', 'dir_b'])}/{src.lower()}.mp4"
            cur = cursors.get(src, 0.0) + round(rng.uniform(0.1, 1.5), 3)
            dur = round(rng.uniform(0.35, 3.0), 3)
            r: dict[str, Any] = {
                "source": src,
                "start": round(cur, 3),
                "end": round(cur + dur, 3),
                "beat": f"beat-{idx}",
            }
            if src == "BROLL" or rng.random() < 0.2:
                r["speechless"] = True
            else:
                if rng.random() < 0.5:
                    r["edgeKindStart"] = rng.choice(edges)
                if rng.random() < 0.5:
                    r["edgeKindEnd"] = rng.choice(edges)
            if rng.random() < 0.3:
                r["speed"] = rng.choice((1.0, 1.1, 1.25, 1.5))
            ranges.append(r)
            cursors[src] = cur + dur
        return {"sources": used_sources, "ranges": ranges}

    return _gen


def gen_geometry_case() -> Gen[dict[str, Any]]:
    canvases = (
        {"w": 1920, "h": 1080},
        {"w": 1080, "h": 1920},
        {"w": 1080, "h": 1080},
        {"w": 1280, "h": 720},
    )

    def _gen(rng: random.Random) -> dict[str, Any]:
        canvas = dict(rng.choice(canvases))
        cw, ch = canvas["w"], canvas["h"]
        cap_h = rng.randint(80, max(90, ch // 5))
        cap_top = rng.random() < 0.35
        caption = {
            "x": 0,
            "y": 0 if cap_top else ch - cap_h,
            "w": cw,
            "h": cap_h,
        }
        layout = rng.choice(("left", "right", "top", "bottom", "circle", "center-band"))
        if layout == "left":
            pw = rng.randint(200, cw // 2)
            person = {"x": 0, "y": 0, "w": pw, "h": ch}
        elif layout == "right":
            pw = rng.randint(200, cw // 2)
            person = {"x": cw - pw, "y": 0, "w": pw, "h": ch}
        elif layout == "top":
            ph = rng.randint(200, ch // 2)
            person = {"x": 0, "y": 0, "w": cw, "h": ph}
        elif layout == "bottom":
            ph = rng.randint(200, ch // 2)
            person = {"x": 0, "y": ch - ph, "w": cw, "h": ph}
        elif layout == "circle":
            r = rng.randint(60, min(cw, ch) // 6)
            person = {
                "x": rng.randint(r, cw - r) - r,
                "y": rng.randint(r, ch - r) - r,
                "w": 2 * r,
                "h": 2 * r,
            }
        else:
            pw = rng.randint(150, cw // 3)
            ph = rng.randint(150, ch // 3)
            person = {
                "x": rng.randint(0, cw - pw),
                "y": rng.randint(0, ch - ph),
                "w": pw,
                "h": ph,
            }
        return {"canvas": canvas, "person": person, "caption": caption}

    return _gen


def gen_audio_pcm(
    *,
    sr_choices: tuple[int, ...] = (8000, 16000),
    min_dur_s: float = 0.25,
    max_dur_s: float = 0.50,
) -> Gen[tuple[Any, int]]:
    assert np is not None, "numpy required for gen_audio_pcm"

    def _gen(rng: random.Random) -> tuple[Any, int]:
        sr = rng.choice(sr_choices)
        dur = rng.uniform(min_dur_s, max_dur_s)
        n = max(160, int(round(sr * dur)))
        channels = rng.choice((1, 2))
        dtype = rng.choice((np.int16, np.float32, np.float64, np.int32, np.uint8))
        mode = rng.choice(("quiet", "speech_only", "speech_pause_breath"))
        t = np.arange(n, dtype=np.float64) / sr
        if mode == "quiet":
            amp = 10.0 ** (rng.uniform(-70.0, -56.0) / 20.0)
            mono = amp * np.sin(2.0 * np.pi * 220.0 * t)
        elif mode == "speech_only":
            amp = 10.0 ** (rng.uniform(-22.0, -10.0) / 20.0)
            mono = amp * np.sin(2.0 * np.pi * 180.0 * t)
        else:
            mono = np.zeros(n, dtype=np.float64)
            s_end = int(n * 0.25)
            b_start = int(n * 0.45)
            b_end = int(n * 0.78)
            s2_start = int(n * 0.85)
            mono[:s_end] = 0.25 * np.sin(2.0 * np.pi * 180.0 * t[:s_end])
            mono[s2_start:] = 0.25 * np.sin(2.0 * np.pi * 190.0 * t[s2_start:])
            # High-frequency breath noise in pause window
            nr = np.random.default_rng(rng.randint(0, 100000))
            mono[b_start:b_end] = 0.03 * nr.standard_normal(b_end - b_start)

        if channels == 2:
            arr = np.stack([mono, mono * 0.95], axis=1)
        else:
            arr = mono

        if dtype == np.int16:
            pcm = np.clip(np.rint(arr * 32767.0), -32768, 32767).astype(np.int16)
        elif dtype == np.int32:
            pcm = np.clip(np.rint(arr * 2147483647.0), -2147483648, 2147483647).astype(np.int32)
        elif dtype == np.uint8:
            pcm = np.clip(np.rint(arr * 127.0 + 128.0), 0, 255).astype(np.uint8)
        else:
            pcm = arr.astype(dtype)
        return pcm, sr

    return _gen


def gen_review_record(
    *,
    chapter_ids: tuple[str, ...] = ("c1", "c2"),
    unit_ids: tuple[str, ...] = ("u1", "u2", "u_missing"),
    snapshots: tuple[str, ...] = ("snap-cur", "snap-old"),
) -> Gen[dict[str, Any]]:
    def _gen(rng: random.Random) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "text": rng.choice(("改这里节奏", "换一张图", "", "   ")),
            "createdAt": f"2026-12-06T10:{rng.randint(0,59):02d}:{rng.randint(0,59):02d}.000Z",
        }
        phase = rng.choice((None, "storyboard", "overall", "approval"))
        if phase is not None:
            rec["phase"] = phase
        kind = rng.choice((None, "browser-approval", "chat-approval"))
        if kind is not None:
            rec["kind"] = kind
        cid = rng.choice((None, *chapter_ids))
        if cid is not None:
            rec["chapterId"] = cid
        uid = rng.choice((None, *unit_ids))
        if uid is not None:
            rec["unitId"] = uid
        snap = rng.choice((None, *snapshots))
        if snap is not None:
            rec["snapshot"] = snap
        return rec

    return _gen


def gen_reuse_shots(*, min_shots: int = 2, max_shots: int = 8) -> Gen[list[dict[str, Any]]]:
    paths = ("/clips/a.mp4", "/clips/b.mp4", "/photos/p1.jpg", "/photos/p2.png")

    def _gen(rng: random.Random) -> list[dict[str, Any]]:
        n = rng.randint(min_shots, max_shots)
        shots: list[dict[str, Any]] = []
        for seq in range(1, n + 1):
            path = rng.choice(paths)
            kind = "photo" if path.startswith("/photos/") else "clip"
            in_pt = round(rng.uniform(0.0, 20.0), 2)
            shots.append({"seq": seq, "path": path, "kind": kind, "in_point": in_pt})
        return shots

    return _gen


def gen_cut_map_and_srt(*, min_cues: int = 2, max_cues: int = 8) -> Gen[dict[str, Any]]:
    def _gen(rng: random.Random) -> dict[str, Any]:
        master_dur = round(rng.uniform(15.0, 120.0), 3)
        n_cuts = rng.randint(1, 4)
        cuts: list[list[float]] = []
        cursor = 0.2
        for _ in range(n_cuts):
            if cursor + 1.5 >= master_dur:
                break
            s = round(cursor + rng.uniform(0.2, 2.5), 3)
            e = round(min(master_dur - 0.5, s + rng.uniform(0.2, 2.5)), 3)
            if e > s + 0.05:
                cuts.append([s, e])
                cursor = e + 0.3
        if not cuts:
            cuts = [[0.5, min(1.5, master_dur - 0.5)]]

        n_cues = rng.randint(min_cues, max_cues)
        cues: list[dict[str, Any]] = []
        c_cur = 0.0
        step = (master_dur - 0.2) / max(1, n_cues)
        for i in range(n_cues):
            cs = round(c_cur + rng.uniform(0.05, max(0.06, step * 0.2)), 3)
            ce = round(min(master_dur - 0.05, cs + rng.uniform(0.25, max(0.3, step * 0.7))), 3)
            if ce <= cs:
                ce = round(cs + 0.1, 3)
            cues.append({"index": i + 1, "start": cs, "end": ce, "text": f"句{i + 1}"})
            c_cur = ce + 0.05
        return {"masterDuration": master_dur, "cuts": cuts, "cues": cues}

    return _gen


def gen_jsx_text_scene() -> Gen[dict[str, Any]]:
    anchors = ("start", "middle", "end")
    texts = ("Title", "A", "中文标题测试内容", "Longer English Headline Here")

    def _gen(rng: random.Random) -> dict[str, Any]:
        return {
            "x": rng.randint(0, 1920),
            "y": rng.randint(40, 1080),
            "fontSize": rng.choice((24, 36, 48, 64)),
            "textAnchor": rng.choice(anchors),
            "text": rng.choice(texts),
        }

    return _gen
