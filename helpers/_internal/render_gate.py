#!/usr/bin/env python3
"""渲染门禁：没有人看过这一版，就不许渲成片。

口头规则拦不住渲染。2026-10-21 的 XHS 项目里，"确认之后才渲"写在 SKILL 里，还是
渲出了一版 43 秒的成片——因为渲染命令本身不检查任何东西。这个工具把那条规则变成
一道可执行的门禁：**至少一条出片授权覆盖当前审阅快照**，才打印放行。

判据（双轨二选一）
------------------
1. `review/review_data.json` 存在，且带 `snapshot`（构建时算的工程指纹）；
2. `review/review-submissions.json`（surface 声明的那份）或 `feedback/*.jsonl` 里
   至少有一条覆盖当前快照的记录——可以是浏览器人工提交，也可以是作者在对话中
   明确指示导出后通过 `--approve-in-chat --approval-note "<原话>"` 写入的 `chat-approval` 审计记录；
3. 浏览器人工提交要求 `sourceManifest` 里的文件与快照记录一致（防止旧审阅
   覆盖未看过的改动）；而显式 `--approve-in-chat` 允许在审阅后有对话指令微调
   时务实放行，把当前实时源码指纹（`liveSourceHash`）与漂移标识
   （`driftedFromReview`）写入审计条目；授权后若源码再次修改，裸跑门禁仍会拦截。

工程态预览不拦：`--engineering --out <project>/edit/_engineering/xxx.mp4` 放行，
但输出必须真的落在 `edit/_engineering/` 里，不能拿它渲 `final.mp4`。

用法与退出码
------------
    python3 helpers/_internal/render_gate.py <project>
    python3 helpers/_internal/render_gate.py <project> --out <final.mp4>
    python3 helpers/_internal/render_gate.py <project> --approve-in-chat --approval-note "<作者明确出片原话>"
    python3 helpers/_internal/render_gate.py <project> --engineering --out <edit/_engineering/cut.mp4>
    python3 helpers/_internal/render_gate.py <project> --json

退出 0 = 放行；1 = 拒绝；2 = 无法判断（缺审阅数据，先 build_review）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

SURFACE_REL = "review/review-surface.json"
SUBMISSIONS_REL = "review/review-submissions.json"
APPROVALS_REL = "review/approvals.json"
REVIEW_DATA_REL = "review/review_data.json"
FEEDBACK_DIR = "feedback"
ENGINEERING_REL = "edit/_engineering"
SUBMISSIONS_CONTRACT_VERSION = "video-craft-review-submissions/1.0.0"
APPROVALS_CONTRACT_VERSION = "video-craft-review-approvals/1.0.0"
SUBMISSIONS_SURFACE = "video-craft/visual"
DEFAULT_APPROVAL_NOTE = "作者在对话中明确授权导出"
_PLACEHOLDER_APPROVAL_NOTES = frozenset({
    DEFAULT_APPROVAL_NOTE.lower(),
    "ok",
    "okay",
    "yes",
    "yep",
    "lgtm",
    "approved",
    "approve",
    "confirm",
    "confirmed",
    "auto",
    "default",
    "placeholder",
    "none",
    "null",
    "n/a",
    "na",
    "tbd",
    "export",
    "ship",
    "pass",
    "chat-approval",
    "导出",
    "同意",
    "确认",
    "通过",
    "好的",
    "可以",
    "没问题",
    "已确认",
    "已授权",
    "默认",
    "自动授权",
    "对话授权",
    "授权导出",
    "明确授权",
})


def validate_approval_note(note: str | None) -> tuple[bool, str]:
    """Validate that --approval-note records an explicit user export quote, not blank/placeholder."""
    if note is None:
        return False, (
            "使用 --approve-in-chat 时 --approval-note 为必填项："
            "请传入作者在当前对话中明确指示导出成片的原话（例如 \"把第3镜改快后直接导出成片\"）"
        )
    cleaned = str(note).strip()
    if not cleaned:
        return False, (
            "使用 --approve-in-chat 时 --approval-note 不能为空："
            "请传入作者在当前对话中明确指示导出成片的原话（例如 \"把第3镜改快后直接导出成片\"）"
        )
    if not any(ch.isalnum() for ch in cleaned):
        return False, (
            "--approval-note 无有效文字内容："
            "请传入作者在当前对话中明确指示导出成片的原话"
        )
    if len(cleaned) < 4:
        return False, (
            f"--approval-note 内容过短（{len(cleaned)} 字，至少 4 字）："
            "必须传入作者在当前对话中明确指示导出成片的原话"
        )
    normalized = cleaned.rstrip("。.!！?？").strip().lower()
    if normalized in _PLACEHOLDER_APPROVAL_NOTES:
        return False, (
            f"--approval-note 不能使用通用占位符（{cleaned!r}）："
            "请传入作者在当前对话中明确指示导出成片的原话"
        )
    return True, ""


def _invalid_approval_report(project: Path, out: Path | None, reason: str) -> dict:
    return {
        "ok": False,
        "evaluable": True,
        "project": str(project),
        "out": str(out) if out else None,
        "engineering": False,
        "reasons": [reason],
        "notes": [],
        "snapshot": None,
        "submissions": 0,
        "covering": 0,
        "sources": [],
    }


def project_root(arg: str) -> Path:
    """统一实现见 `helpers/_internal/_paths.py`（合并地图 M3）。"""
    from _paths import resolve
    return resolve(arg)[0]


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def submissions_path(project: Path) -> Path:
    """surface 声明哪份提交文件，就用哪份；没有 surface 时退回默认名。"""
    surface = project / SURFACE_REL
    doc = read_json(surface)
    if isinstance(doc, dict) and doc.get("feedback"):
        return (surface.parent / str(doc["feedback"])).resolve()
    return project / SUBMISSIONS_REL


def approvals_path(project: Path) -> Path:
    """出片授权独立台账（review/approvals.json），与审阅意见物理分离。"""
    return project / APPROVALS_REL


def load_approvals(project: Path) -> tuple[list[dict], list[str]]:
    """只读取 review/approvals.json 中的显式出片授权记录（纯反馈永不放行）。"""
    records: list[dict] = []
    sources: list[str] = []
    path = approvals_path(project)
    doc = read_json(path)
    if isinstance(doc, dict) and isinstance(doc.get("records"), list):
        records.extend(r for r in doc["records"] if isinstance(r, dict))
        sources.append(str(path.relative_to(project)) if path.is_relative_to(project) else str(path))
    return records, sources


def load_records(project: Path) -> tuple[list[dict], list[str]]:
    """兼容查询：返回当前出片授权记录；审阅意见不再作为授权依据。"""
    return load_approvals(project)


def manifest_drift(project: Path, manifest) -> list[str]:
    """sourceManifest 与磁盘不一致的条目（文件被改 / 被删 / 被换）。"""
    drift = []
    if not isinstance(manifest, list) or not manifest:
        return ['缺 sourceManifest；旧审阅请重新 build_review.py 并核对新版本']
    from state_fingerprint import sha256, source_paths
    known = {str(x.get('path')) for x in manifest if isinstance(x, dict)}
    critical = [key for key in source_paths(project, include_review=False)
                if key.startswith('remotion/src/')]
    critical += [key for key in ('frame.json', 'material/frame/tokens.json', 'edit/edl.json',
                                  'edit/cut-map.json', 'edit/subtitles.srt', 'timeline/timeline.json',
                                  'edit/timeline/timeline.json') if (project / key).is_file()]
    for key in critical:
        if key not in known: drift.append(f'{key}（缺关键来源记录；重新 build_review.py）')
    for item in manifest:
        if not isinstance(item, dict):
            drift.append('sourceManifest 条目无效；重新 build_review.py')
            continue
        rel = str(item.get("path") or "")
        if not rel:
            drift.append('sourceManifest 缺 path；重新 build_review.py')
            continue
        path = project / rel
        if not path.is_file():
            drift.append(f"{rel}（不在了）")
            continue
        digest = item.get('sha256')
        if not isinstance(digest, str) or len(digest) != 64:
            drift.append(f'{rel}（缺内容哈希；旧清单需重新 build_review.py）')
        elif item.get('size') != path.stat().st_size or digest != sha256(path):
            drift.append(f'{rel}（内容已变）')
    return drift


def _latest(records: list[dict]) -> str:
    stamps = [str(r.get("createdAt") or "") for r in records]
    stamps = [s for s in stamps if s]
    return max(stamps) if stamps else "时间未记录"


def evaluate(project: Path, out: Path | None = None, engineering: bool = False) -> dict:
    report: dict = {
        "ok": False, "evaluable": True, "project": str(project),
        "out": str(out) if out else None, "engineering": engineering,
        "reasons": [], "notes": [], "snapshot": None,
        "submissions": 0, "covering": 0, "sources": [],
    }

    if engineering:
        tip = project / ENGINEERING_REL
        if out is None:
            report["reasons"].append(
                "--engineering 必须同时给 --out，并落在 "
                f"{ENGINEERING_REL}/ 下：工程态预览也要有地方落，"
                "而且这个开关不能用来渲成片")
            return report
        try:
            out.resolve().relative_to(tip.resolve())
        except ValueError:
            report["reasons"].append(
                f"--engineering 的 --out 必须落在 {ENGINEERING_REL}/ 里，"
                f"收到 {out}。成片不走这条路")
            return report
        report.update(ok=True, engineeringBypass=True)
        report["notes"].append(
            "工程态预览：只允许落在 edit/_engineering/；它不是交付成片，"
            "不能改个文件名当成品")
        return report

    data_path = project / REVIEW_DATA_REL
    data = read_json(data_path)
    if not isinstance(data, dict):
        report["evaluable"] = False
        report["reasons"].append(
            f"读不到 {REVIEW_DATA_REL}：还没有审阅快照。"
            "先跑 build_review.py 并交给人审")
        return report
    snapshot = str(data.get("snapshot") or "").strip()
    if not snapshot:
        report["evaluable"] = False
        report["reasons"].append(
            f"{REVIEW_DATA_REL} 没有 snapshot 字段：这份审阅数据不是当前构建器写的，"
            "无法判断人看的是哪一版。重新 build_review")
        return report
    report["snapshot"] = snapshot

    drift = manifest_drift(project, data.get("sourceManifest"))
    records, sources = load_approvals(project)
    report["submissions"] = len(records)
    report["sources"] = sources
    covering = [r for r in records if str(r.get("snapshot") or "") == snapshot]
    report["covering"] = len(covering)

    from state_fingerprint import source_digest
    live_hash = source_digest(project)
    report["liveSourceHash"] = live_hash

    sub_path = submissions_path(project)
    sub_doc = read_json(sub_path)
    sub_approval = sub_doc.get("approval") if isinstance(sub_doc, dict) else None
    env_err = ""
    if isinstance(sub_approval, dict):
        env_ok, env_entry, env_err = validate_browser_approval_envelope(
            project, sub_approval, data=data, live_hash=live_hash, drift=drift,
        )
        if env_ok and env_entry is not None:
            already_recorded = any(
                r.get("kind") == "browser-approval"
                and str(r.get("snapshot") or "") == env_entry["snapshot"]
                and str(r.get("liveSourceHash") or "") == env_entry["liveSourceHash"]
                and str(r.get("note") or "") == env_entry["note"]
                for r in covering
            )
            if not already_recorded:
                covering.append(env_entry)
                report["covering"] = len(covering)
                report["submissions"] = len(records) + 1
                sub_src = str(sub_path.relative_to(project)) if sub_path.is_relative_to(project) else str(sub_path)
                if sub_src not in sources:
                    sources.append(sub_src)

    chat_covering = [
        r for r in covering
        if r.get("kind") == "chat-approval" or r.get("source") == "chat"
    ]
    chat_covers_live = any(
        r.get("liveSourceHash") == live_hash for r in chat_covering
    ) or (not drift and any(not r.get("liveSourceHash") for r in chat_covering))
    browser_covering = [r for r in covering if r not in chat_covering]
    browser_covers_live = (not drift) and any(
        (not r.get("liveSourceHash") or r.get("liveSourceHash") == live_hash)
        for r in browser_covering
    )

    if drift and not chat_covers_live:
        report["reasons"].append(
            "审阅快照之后源又改过，这一版还没重建："
            + "、".join(drift[:6]) + ("…" if len(drift) > 6 else ""))
        report["notes"].append(
            "重新 build_review.py 让人看过新一版，或按当前对话作者明确授权加 --approve-in-chat 导出")

    if not records and not covering:
        if isinstance(sub_approval, dict) and sub_approval.get("approved") is True and env_err and not drift:
            report["reasons"].append(
                f"{env_err}（纯反馈意见不解锁导出；请重新在审阅面确认或使用 --approve-in-chat）"
            )
        else:
            report["reasons"].append(
                "没有任何出片授权记录（review/approvals.json 为空，纯反馈意见不解锁导出）："
                "请在审阅面确认可导出，或在对话明确授权后传入 --approve-in-chat")
    elif not covering:
        seen = sorted({str(r.get("snapshot") or "（未记录）") for r in records})
        report["reasons"].append(
            "有出片授权，但没有一条覆盖当前快照 "
            f"{snapshot}。已有授权对应的快照：{'、'.join(seen[:5])}"
            + ("…" if len(seen) > 5 else ""))
        report["notes"].append(
            "授权只证明人看过它自己那一版；改过源之后必须重建审阅或重新授权")
    elif not chat_covers_live and not browser_covers_live:
        if not drift:
            report["reasons"].append(
                "浏览器出片授权对应的源码哈希已过期（请重新在审阅面确认可导出，或传入 --approve-in-chat）"
            )
    else:
        chat_count = len(chat_covering)
        if chat_count:
            if drift and chat_covers_live:
                report["notes"].append(
                    f"会话出片授权已覆盖最新源码指纹 {live_hash[:12]}（审阅快照后有对话指令修改，共 {chat_count} 条授权，最近 {_latest(covering)}）")
            else:
                report["notes"].append(
                    f"{len(covering)} 条出片授权覆盖当前快照（含 {chat_count} 条会话授权，最近 {_latest(covering)}）")
        else:
            report["notes"].append(
                f"{len(covering)} 条浏览器出片授权覆盖当前快照（最近 {_latest(covering)}）")

    report["ok"] = not report["reasons"]
    return report


def _write_json_atomic(path: Path, doc: dict) -> None:
    """Write JSON atomically via same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _append_approval_entry(project: Path, entry: dict) -> dict:
    target = approvals_path(project)
    existing = read_json(target)
    if target.is_file() and not isinstance(existing, dict):
        try:
            raw = target.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        if raw.strip():
            report = evaluate(project, None, False)
            report["ok"] = False
            report["reasons"].append(f"出片授权记录文件损坏且非空，已拒绝覆盖：{target}")
            return report

    doc = dict(existing) if isinstance(existing, dict) else {}
    if not doc.get("contract_version"):
        doc["contract_version"] = APPROVALS_CONTRACT_VERSION
    if not doc.get("surface"):
        doc["surface"] = SUBMISSIONS_SURFACE
    records = list(doc.get("records")) if isinstance(doc.get("records"), list) else []
    records.append(entry)
    doc["records"] = records
    doc["updated_at"] = entry["createdAt"]
    _write_json_atomic(target, doc)
    return evaluate(project, None, False)


def validate_browser_approval_envelope(
    project: Path,
    approval: object,
    *,
    data: dict | None = None,
    live_hash: str | None = None,
    drift: list[str] | None = None,
) -> tuple[bool, dict | None, str]:
    """Validate a top-level `approval` envelope from review-submissions.json."""
    if not isinstance(approval, dict):
        return False, None, "授权载荷格式无效"
    if approval.get("approved") is not True:
        return False, None, "未开启导出确认（approved != true）"
    kind = str(approval.get("kind") or "").strip()
    if kind != "browser-approval":
        return False, None, f"不支持的授权类型：{kind or '（缺失）'}"

    review_data = data if isinstance(data, dict) else read_json(project / REVIEW_DATA_REL)
    snapshot = str(review_data.get("snapshot") or "").strip() if isinstance(review_data, dict) else ""
    if not snapshot:
        return False, None, "缺少审阅快照（review/review_data.json）"

    snap_hash = str(approval.get("snapshotHash") or approval.get("snapshot") or "").strip()
    if not snap_hash or snap_hash != snapshot:
        return False, None, f"浏览器授权快照不匹配（收到 {snap_hash or '空'}，当前 {snapshot}）"

    active_drift = manifest_drift(project, review_data.get("sourceManifest")) if drift is None else drift
    if active_drift:
        return False, None, "审阅快照之后源又改过：" + "、".join(active_drift[:4])

    if live_hash is None:
        from state_fingerprint import source_digest
        live_hash = source_digest(project)

    env_live = str(approval.get("liveSourceHash") or "").strip()
    if env_live and env_live != live_hash:
        return False, None, f"浏览器授权源码哈希不匹配（收到 {env_live[:12]}，当前 {live_hash[:12]}）"

    note_text = str(approval.get("note") or "").strip() or "网页快捷确认可导出"
    created_at = str(approval.get("createdAt") or "").strip() or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry = {
        "phase": "approval",
        "kind": "browser-approval",
        "source": "browser",
        "createdAt": created_at,
        "snapshot": snapshot,
        "snapshotHash": snap_hash,
        "liveSourceHash": env_live or live_hash,
        "driftedFromReview": False,
        "note": note_text,
    }
    return True, entry, ""


def sync_browser_approval_envelope(
    project: Path,
    approval: object,
    *,
    dry_run: bool = False,
) -> dict:
    """Validate and idempotently record top-level browser approval into review/approvals.json."""
    project = Path(project)
    if not isinstance(approval, dict) or approval.get("approved") is not True:
        return {"status": "ignored", "recorded": False}

    ok, entry, err = validate_browser_approval_envelope(project, approval)
    if not ok or entry is None:
        return {"status": "skipped", "recorded": False, "reason": err}

    existing_records, _ = load_approvals(project)
    already = any(
        r.get("kind") == "browser-approval"
        and str(r.get("snapshot") or "") == entry["snapshot"]
        and str(r.get("liveSourceHash") or "") == entry["liveSourceHash"]
        and str(r.get("note") or "") == entry["note"]
        for r in existing_records
    )
    if already:
        return {
            "status": "already-recorded",
            "recorded": False,
            "snapshot": entry["snapshot"],
            "liveSourceHash": entry["liveSourceHash"],
            "note": entry["note"],
        }

    if dry_run:
        return {
            "status": "would-record",
            "recorded": False,
            "snapshot": entry["snapshot"],
            "liveSourceHash": entry["liveSourceHash"],
            "note": entry["note"],
        }

    report = _append_approval_entry(project, entry)
    if not report.get("ok"):
        return {
            "status": "error",
            "recorded": False,
            "reason": "；".join(report.get("reasons") or ["写入授权账本失败"]),
        }
    return {
        "status": "recorded",
        "recorded": True,
        "snapshot": entry["snapshot"],
        "liveSourceHash": entry["liveSourceHash"],
        "note": entry["note"],
    }


def record_browser_approval(project: Path, note: str | None = None) -> dict:
    """Record an explicit browser export approval into review/approvals.json."""
    project = Path(project)
    data = read_json(project / REVIEW_DATA_REL)
    if not isinstance(data, dict) or not str(data.get("snapshot") or "").strip():
        return evaluate(project, None, False)
    snapshot = str(data.get("snapshot") or "").strip()
    drift = manifest_drift(project, data.get("sourceManifest"))
    from state_fingerprint import source_digest
    live_hash = source_digest(project)
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry = {
        "phase": "approval",
        "kind": "browser-approval",
        "source": "browser",
        "createdAt": now,
        "snapshot": snapshot,
        "liveSourceHash": live_hash,
        "driftedFromReview": bool(drift),
        "note": (str(note).strip() if note else "作者在审阅面确认可导出"),
    }
    return _append_approval_entry(project, entry)


def record_chat_approval(project: Path, note: str | None = None) -> dict:
    """Record an explicit in-chat export approval with live source fingerprint audit."""
    project = Path(project)
    ok_note, note_err = validate_approval_note(note)
    if not ok_note:
        return _invalid_approval_report(project, None, note_err)

    data = read_json(project / REVIEW_DATA_REL)
    if not isinstance(data, dict) or not str(data.get("snapshot") or "").strip():
        return evaluate(project, None, False)

    snapshot = str(data.get("snapshot") or "").strip()
    drift = manifest_drift(project, data.get("sourceManifest"))
    from state_fingerprint import source_digest
    live_hash = source_digest(project)
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry = {
        "phase": "approval",
        "kind": "chat-approval",
        "source": "chat",
        "createdAt": now,
        "snapshot": snapshot,
        "liveSourceHash": live_hash,
        "driftedFromReview": bool(drift),
        "note": str(note).strip(),
    }
    if drift:
        entry["driftSummary"] = drift[:8]
    return _append_approval_entry(project, entry)


def print_report(report: dict) -> None:
    print(f"渲染门禁 · {report['project']}")
    if report.get("engineeringBypass"):
        print("  ✓ 工程态预览（edit/_engineering/）—— 不要求人工提交")
        for note in report["notes"]:
            print(f"    {note}")
        print("放行：这只是工程态，不是成片。")
        return
    print(f"  当前审阅快照  {report.get('snapshot') or '（没有）'}")
    print(f"  人工提交      {report.get('submissions', 0)} 条，"
          f"覆盖当前快照 {report.get('covering', 0)} 条")
    if report.get("sources"):
        print(f"  提交来源      {'、'.join(report['sources'])}")
    for note in report["notes"]:
        print(f"  · {note}")
    print()
    if report["ok"]:
        print("放行：这一版有人看过，可以渲染"
              + (f" → {report['out']}" if report.get("out") else ""))
        return
    print("拒绝渲染：")
    for reason in report["reasons"]:
        print(f"  × {reason}")
    print()
    print("先 build_review 交给人审：")
    print(f'  python3 "<craft>/helpers/_internal/build_review.py" "{report["project"]}" --mode auto')
    print(f'  python3 "<craft>/helpers/_internal/review_surface.py" "{report["project"]}" --surface-only')
    print("人提交之后再重跑本门禁。工程态预览用 --engineering --out edit/_engineering/...")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="渲染前门禁：覆盖当前审阅快照的出片授权或明确对话授权才放行（未建审阅严防死守）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "退出码：0 放行；1 拒绝；2 无法判断（缺审阅数据）。\n\n"
            "WARNING: --approve-in-chat may ONLY be used when the user has explicitly "
            "instructed exporting in the active conversation.\n"
            "红线警告：--approve-in-chat 仅允许在作者当轮对话已明确指示导出成片时传入，"
            "严禁未获授权时自动注入；允许记录审阅后微调的实时源码指纹并放行导出。"
        ))
    ap.add_argument("project", help="项目根（也可以是 edit/）")
    ap.add_argument("--out", type=Path, default=None,
                    help="即将渲染的输出路径（工程态必须落在 edit/_engineering/）")
    ap.add_argument("--engineering", action="store_true",
                    help="工程态预览放行开关；必须配 --out 且落在 edit/_engineering/")
    ap.add_argument("--approve-in-chat", action="store_true",
                    help="仅在用户于当前对话明确指示导出时使用：必须配 --approval-note 传入用户明确导出原话，核验审阅快照存在后写入含实时源码指纹的会话授权审计记录并放行")
    ap.add_argument("--approval-note", default=None,
                    help="配合 --approve-in-chat 时必填：记录作者在当前对话中明确指示导出成片的原话依据（禁止留空或使用通用占位符）")
    ap.add_argument("--json", action="store_true", help="输出机器可读结果")
    args = ap.parse_args(argv)

    if args.approval_note is not None and not args.approve_in_chat:
        ap.error("--approval-note 只能配合 --approve-in-chat 使用")
    if args.approve_in_chat and args.engineering:
        ap.error("--approve-in-chat 不能与 --engineering 同时使用")

    project = project_root(args.project)
    if not project.is_dir():
        print(f"✗ 项目不存在：{project}", file=sys.stderr)
        return 2
    out = args.out.expanduser() if args.out else None
    if out is not None and not out.is_absolute():
        out = (project / out).resolve()
    if args.approve_in_chat:
        report = record_chat_approval(project, args.approval_note)
        if report["ok"] and out is not None:
            report = evaluate(project, out, False)
        elif out is not None and report.get("out") is None:
            report["out"] = str(out)
    else:
        report = evaluate(project, out, args.engineering)
    report["checkedAt"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)
    if report["ok"]:
        return 0
    return 1 if report.get("evaluable", True) else 2


if __name__ == "__main__":
    sys.exit(main())
