"""只读公共模组解析器（planners-review-core）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_OWNER = "thePlannerIvan"

HERE = Path(__file__).resolve().parent          # <skill>/helpers/_internal/lib
SKILL_ROOT = HERE.parents[2]                    # <skill>
SKILLS_ROOT = SKILL_ROOT.parent
REPO_ROOT = SKILLS_ROOT.parent


def _is_category_dir(path: Path) -> bool:
    return path.is_dir() and len(path.name) >= 3 and path.name[:2].isdigit() and path.name[2] == "-"


def repo_categories(repo_root: Path | str | None = None) -> list[Path]:
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    try:
        return sorted(p for p in root.iterdir() if _is_category_dir(p))
    except OSError:
        return []


def _dedupe_paths(paths: list[Path | None]) -> list[Path]:
    seen: set[str] = set()
    ordered: list[Path] = []
    for path in paths:
        if path is None:
            continue
        key = str(path)
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


def module_candidates(
    name: str,
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | str | None = None,
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> list[Path]:
    env_map = os.environ if env is None else env
    home_dir = Path.home() if home is None else Path(home)
    explicit_roots = skills_root is not None or repo_root is not None
    eff_skills_root = SKILLS_ROOT if skills_root is None else Path(skills_root)
    eff_repo_root = REPO_ROOT if repo_root is None else Path(repo_root)

    candidates: list[Path] = []

    modules_home = (env_map.get("PLANNERS_MODULES_HOME") or "").strip()
    if modules_home:
        candidates.append(Path(modules_home) / name)

    candidates.append(eff_skills_root / name)
    for category in repo_categories(eff_repo_root):
        candidates.append(category / name)

    if not explicit_roots:
        for ancestor in list(SKILL_ROOT.parents)[:4]:
            candidates.append(ancestor / name)
            for category in repo_categories(ancestor):
                candidates.append(category / name)

    install_dir = (env_map.get("PLANNERS_MODULES_INSTALL_DIR") or "").strip()
    if install_dir:
        candidates.append(Path(install_dir) / name)
    else:
        candidates.append(home_dir / ".planners-modules" / name)

    for runtime_rel in (".agents/skills", ".codex/skills", ".claude/skills", ".gemini/config/skills"):
        candidates.append(home_dir / runtime_rel / name)

    return _dedupe_paths(candidates)


def module_not_found(name: str, candidates: list[Path]) -> ValueError:
    install_cmd = f"npx skills add https://github.com/{REPO_OWNER}/{name} --skill {name}"
    searched = "\n  ".join(str(path) for path in candidates)
    return ValueError(
        f"找不到公共模组 {name}（只读解析模式，不自动下载）。找过：\n  {searched}\n"
        f"请手动安装：\n  {install_cmd}\n"
        f"或设 PLANNERS_MODULES_HOME 指向已有模组的目录。"
    )


def resolve_module(
    name: str,
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | str | None = None,
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> Path:
    candidates = module_candidates(
        name,
        env=env,
        home=home,
        skills_root=skills_root,
        repo_root=repo_root,
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise module_not_found(name, candidates)


def module_script(
    name: str,
    rel_path: str,
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | str | None = None,
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> Path:
    path = resolve_module(
        name,
        env=env,
        home=home,
        skills_root=skills_root,
        repo_root=repo_root,
    ) / rel_path
    if not path.exists():
        raise ValueError(f"公共模组 {name} 里没有这个脚本：{rel_path}")
    return path


if __name__ == "__main__":
    if "--check" in sys.argv:
        for module in ("planners-review-core",):
            try:
                print(f"✓ {module} → {resolve_module(module)}")
            except ValueError as error:
                print(f"✗ {module}：{str(error).splitlines()[0]}")
