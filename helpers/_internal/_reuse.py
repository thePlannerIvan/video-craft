#!/usr/bin/env python3
"""通用 5 秒素材防重账本（ReuseLedger）与素材清单（material-inventory.json）校验底座。

从已退场的独立蒙太奇管线中抽离出来，供统一执行分镜 `film.py` 与属性测试共享唯一判据。
"""
from __future__ import annotations

import json
from pathlib import Path

INVENTORY_NAME = "material-inventory.json"
MIN_REUSE_GAP = 5.0


class Fail(Exception):
    """素材清单校验或防重失败，带一句人能读的原因。"""


class ReuseLedger:
    """同一素材被用了两次没有？唯一的判据实现。

    - `clip`：同一文件的两个入点相差 < `min_gap`（默认 5s）判重；
    - `photo`：同一文件第二次出现即判重——照片没有「入点」，换个数字还是同一张；
    - 说明里带文件名与上一次的镜号，才指得出该换哪一镜。
    """

    def __init__(self, min_gap: float = MIN_REUSE_GAP) -> None:
        self.min_gap = float(min_gap)
        self._seen: dict[str, list[tuple[str, float, int]]] = {}

    def note(self, path: Path | str, kind: str, in_point: float, seq: int) -> str | None:
        """登记一镜，返回与更早镜头的冲突说明（None = 不重复）。冲突也登记。"""
        name = Path(str(path)).name
        key = str(Path(str(path)).resolve())
        prev = self._seen.setdefault(key, [])
        reason = None
        for prev_kind, prev_in, prev_seq in prev:
            if kind == "photo" or prev_kind == "photo":
                reason = (
                    f"素材重复：{name} 是照片，第 {prev_seq} 镜已用过同一文件；"
                    f"照片换个入点也还是同一张，一条素材只用一次"
                )
                break
            gap = abs(float(in_point) - prev_in)
            if gap < self.min_gap:
                reason = (
                    f"素材重复：{name} 与第 {prev_seq} 镜是同一文件上相隔 {gap:.1f}s 的两段"
                    f"（入点差 < {self.min_gap:g}s）；换素材，或把入点拉开"
                )
                break
        prev.append((kind, float(in_point), seq))
        return reason


def inventory_files(mat: Path, edit: Path) -> list[Path]:
    """管这条素材的清单：从素材目录往上找，找到项目根为止。"""
    root = edit.parent.resolve()
    cur = mat.parent.resolve()
    chain = [cur]
    while cur != cur.parent:
        cur = cur.parent
        chain.append(cur)
    if root in chain:
        chain = chain[: chain.index(root) + 1]
    else:
        chain = [mat.parent.resolve()]
    return [d / INVENTORY_NAME for d in chain if (d / INVENTORY_NAME).is_file()]


def same_material(row: dict, inv_dir: Path, mat: Path) -> bool:
    target = mat.resolve()
    raw = row.get("path")
    if raw:
        cand = Path(str(raw)).expanduser()
        try:
            if (cand if cand.is_absolute() else inv_dir / cand).resolve() == target:
                return True
        except OSError:
            pass
    name = str(row.get("name") or "")
    if name:
        try:
            if (inv_dir / name).resolve() == target:
                return True
        except OSError:
            pass
    return False


def inventory_row(mat: Path, edit: Path, cache: dict) -> tuple[Path, dict, int] | None:
    """这条素材在清单里的 (清单路径, 行, 第几行) —— 没登记返回 None。"""
    for inv in inventory_files(mat, edit):
        doc = cache.get(inv)
        if doc is None:
            try:
                doc = json.loads(inv.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise Fail(f"素材清单读不出来：{inv}（{exc}）") from exc
            cache[inv] = doc
        rows = doc.get("rows") if isinstance(doc, dict) else None
        for line, row in enumerate(rows or [], 1):
            if isinstance(row, dict) and same_material(row, inv.parent, mat):
                return inv, row, line
    return None


def require_inventory(mat: Path, edit: Path, cache: dict, shot_i: int | str) -> None:
    """每镜素材都要在清单里、summary 非空、usable != false；否则抛 Fail 并指出哪一镜哪一行。"""
    found = inventory_row(mat, edit, cache)
    if found is None:
        raise Fail(
            f"第 {shot_i} 镜的素材没有登记进素材清单：{mat}\n"
            f"先跑 scan_materials.py <素材目录> 生成 {INVENTORY_NAME} 并填「画面一句话」；"
            f"清单不存在或没登记时不放行（不静默跳过）"
        )
    inv, row, line = found
    if not str(row.get("summary") or "").strip():
        raise Fail(
            f"第 {shot_i} 镜的素材清单行没填 summary（{inv.name} 第 {line} 行，{mat.name}）："
            f"补「主体 + 景别 + 色调 + 有没有文字」再 verify"
        )
    if row.get("usable") is False:
        raise Fail(
            f"第 {shot_i} 镜的素材在清单里标了 usable=false（{inv.name} 第 {line} 行，"
            f"{mat.name}）：换成可用素材；清单说不可用的不进分镜"
        )
