"""실패 로그에서 관련 파일을 찾아 LLM 컨텍스트를 만든다."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# Python traceback, pytest 요약, 일반 컴파일러 형식(path:line[:col])
_PATH_PATTERNS = [
    re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)'),
    re.compile(r"(?m)^(?P<path>[\w./\\-]+\.\w+):(?P<line>\d+)(?::\d+)?[:\s]"),
    re.compile(r"(?P<path>[\w./-]+\.(?:py|js|ts|java|go|rs|rb|kt|c|cc|cpp|h)):(?P<line>\d+)"),
]
_SOURCE_EXT = {".py", ".js", ".ts", ".tsx", ".java", ".go", ".rs", ".rb", ".kt", ".c", ".cc",
               ".cpp", ".h", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json"}
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", "dist", "build"}


@dataclass
class RepairContext:
    failure_log: str
    files: dict[str, str] = field(default_factory=dict)   # repo 상대경로 → 내용
    tree: list[str] = field(default_factory=list)


def _resolve(repo: Path, raw: str) -> Path | None:
    raw = raw.replace("\\", "/")
    p = Path(raw)
    candidates = [p] if p.is_absolute() else [repo / p]
    # 컨테이너 경로(/workspace/...)나 CI 러너 절대경로 → 레포 기준으로 뒤에서부터 매칭
    parts = p.parts
    for i in range(len(parts)):
        candidates.append(repo / Path(*parts[i:]))
    for c in candidates:
        try:
            c = c.resolve()
            if c.is_file() and repo.resolve() in c.parents:
                return c
        except (OSError, ValueError):
            continue
    return None


def referenced_files(repo: Path, log: str) -> list[Path]:
    found: list[Path] = []
    for rx in _PATH_PATTERNS:
        for m in rx.finditer(log):
            p = _resolve(repo, m.group("path"))
            if p and p not in found and "site-packages" not in str(p):
                found.append(p)
    return found


def _imports_of(path: Path, repo: Path) -> list[Path]:
    """테스트 파일이 import 하는 로컬 모듈도 함께 포함 (버그는 보통 테스트가 아닌 대상 코드에 있음)."""
    if path.suffix != ".py":
        return []
    out = []
    for m in re.finditer(r"(?m)^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", path.read_text(errors="replace")):
        mod = (m.group(1) or m.group(2)).replace(".", "/")
        for cand in (repo / f"{mod}.py", repo / mod / "__init__.py", repo / "src" / f"{mod}.py"):
            if cand.is_file():
                out.append(cand)
    return out


def repo_tree(repo: Path, limit: int = 200) -> list[str]:
    out = []
    for p in sorted(repo.rglob("*")):
        if any(part in _SKIP_DIRS for part in p.relative_to(repo).parts):
            continue
        if p.is_file() and p.suffix in _SOURCE_EXT:
            out.append(str(p.relative_to(repo)))
            if len(out) >= limit:
                break
    return out


def collect_context(repo: Path, failure_log: str, max_files: int = 8,
                    max_file_chars: int = 20_000, extra_files: list[str] | None = None) -> RepairContext:
    repo = Path(repo).resolve()
    files: list[Path] = referenced_files(repo, failure_log)
    # 로그에 등장한 파일 → 그 파일이 import 하는 로컬 모듈 → 한 단계 더 (최대 max_files)
    frontier = list(files)
    for _depth in range(2):
        nxt = []
        for f in frontier:
            for imp in _imports_of(f, repo):
                if imp not in files:
                    files.append(imp)
                    nxt.append(imp)
        frontier = nxt
    for e in extra_files or []:
        p = (repo / e).resolve()
        if p.is_file() and p not in files:
            files.append(p)

    ctx = RepairContext(failure_log=failure_log, tree=repo_tree(repo))
    for f in files[:max_files]:
        text = f.read_text(encoding="utf-8", errors="replace")
        if len(text) > max_file_chars:
            text = text[:max_file_chars] + "\n# ...(잘림)..."
        ctx.files[str(f.relative_to(repo))] = text
    return ctx
