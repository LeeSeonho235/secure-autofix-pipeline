"""LLM 응답 파싱 및 패치 적용.

LLM 에게 요구하는 출력 형식 (aider 스타일 SEARCH/REPLACE 블록):

    ## ANALYSIS
    원인 설명...

    ### FILE: shop/discount.py
    <<<<<<< SEARCH
    기존 코드 (정확히 일치)
    =======
    새 코드
    >>>>>>> REPLACE

전체 파일을 다시 쓰게 하는 방식보다 토큰이 적게 들고, 의도치 않은 변경이 줄어든다.
"""

from __future__ import annotations

import difflib
import fnmatch
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

_FILE_HDR = re.compile(r"(?m)^#{2,4}\s*FILE:\s*`?(?P<path>[^\s`]+)`?\s*$")
_BLOCK = re.compile(
    r"<<<<<<< SEARCH\n(?P<search>.*?)(?:\n)?=======\n(?P<replace>.*?)(?:\n)?>>>>>>> REPLACE",
    re.DOTALL,
)
_ANALYSIS = re.compile(r"(?s)##\s*ANALYSIS\s*\n(?P<body>.*?)(?=\n#{2,4}\s*FILE:|\Z)")


class PatchError(Exception):
    pass


@dataclass
class Edit:
    path: str
    search: str
    replace: str


@dataclass
class ParsedResponse:
    analysis: str
    edits: list[Edit] = field(default_factory=list)


def parse_response(text: str) -> ParsedResponse:
    text = text.replace("\r\n", "\n")
    m = _ANALYSIS.search(text)
    analysis = m.group("body").strip() if m else ""
    edits: list[Edit] = []
    headers = list(_FILE_HDR.finditer(text))
    for i, h in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        section = text[h.end():end]
        for b in _BLOCK.finditer(section):
            edits.append(Edit(h.group("path"), b.group("search"), b.group("replace")))
    return ParsedResponse(analysis, edits)


@dataclass
class PatchPolicy:
    """에이전트가 '테스트를 지워서 통과시키는' 꼼수를 쓰지 못하게 막는 정책."""

    protected_globs: tuple[str, ...] = (
        "tests/*", "test/*", "*/tests/*", "*/test/*",
        "test_*.py", "*/test_*.py", "*_test.py", "*/*_test.py", "conftest.py", "*/conftest.py",
        "*_test.go", "*.test.ts", "*.spec.ts", "*.test.js", "*.spec.js",
        ".github/*", "*.lock",
        # 테스트 실행 방식 자체를 바꿀 수 있는 설정 파일 (skip · -k 필터 · addopts 로 우회 방지).
        # 트레이드오프: 의존성 버그(pyproject.toml, package.json)는 에이전트가 고칠 수 없다.
        "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "noxfile.py",
        "package.json", "jest.config.*", "vitest.config.*",
    )
    allow_test_edits: bool = False
    max_files: int = 10

    def check(self, path: str) -> None:
        p = Path(path)
        if p.is_absolute() or ".." in p.parts or (p.parts and p.parts[0] == ".git"):
            raise PatchError(f"허용되지 않는 경로: {path}")
        # 대소문자 · 역슬래시 차이로 우회하지 못하게 정규화한 뒤 비교 (Tests/test_a.py, shop\\test_x.py)
        norm = path.replace("\\", "/").lower()
        if not self.allow_test_edits and any(fnmatch.fnmatchcase(norm, g) for g in self.protected_globs):
            raise PatchError(f"보호된 파일 수정 시도 (테스트/CI 설정): {path}")


def _fuzzy_find(content: str, search: str) -> tuple[int, int] | None:
    """줄 끝 공백/들여쓰기 차이를 허용하는 2차 매칭. 여러 곳과 일치하면 PatchError (정확 일치와 같은 규칙)."""
    c_lines = content.split("\n")
    s_lines = [s.rstrip() for s in search.split("\n")]
    n = len(s_lines)
    norm = [line.rstrip() for line in c_lines]
    stripped = [s.strip() for s in s_lines]
    hits = [i for i in range(len(c_lines) - n + 1)
            if norm[i:i + n] == s_lines or [x.strip() for x in norm[i:i + n]] == stripped]
    if not hits:
        return None
    if len(hits) > 1:
        raise PatchError("SEARCH 블록이 공백 무시 비교에서 여러 번 일치합니다 (더 넓은 문맥 필요)")
    i = hits[0]
    start = sum(len(line) + 1 for line in c_lines[:i])
    end = start + sum(len(line) + 1 for line in c_lines[i:i + n]) - 1
    return start, end


def apply_edits(repo: Path, edits: list[Edit], policy: PatchPolicy | None = None) -> dict[str, tuple[str, str]]:
    """repo 에 직접 적용. 반환: path → (변경 전, 변경 후)."""
    policy = policy or PatchPolicy()
    if not edits:
        raise PatchError("LLM 응답에서 SEARCH/REPLACE 블록을 찾지 못했습니다")
    if len({e.path for e in edits}) > policy.max_files:
        raise PatchError("한 번에 수정 가능한 파일 수를 초과했습니다")

    changes: dict[str, tuple[str, str]] = {}
    for e in edits:
        policy.check(e.path)
        target = (repo / e.path).resolve()
        if repo.resolve() not in target.parents:
            raise PatchError(f"레포 밖 경로: {e.path}")
        before = changes[e.path][1] if e.path in changes else (
            target.read_text(encoding="utf-8") if target.exists() else "")
        if e.search.strip() == "":
            if target.exists() and before.strip():
                raise PatchError(f"빈 SEARCH 는 새 파일 생성에만 쓸 수 있습니다: {e.path}")
            after = e.replace if e.replace.endswith("\n") else e.replace + "\n"
        elif e.search in before:
            if before.count(e.search) > 1:
                raise PatchError(f"SEARCH 블록이 {e.path} 에서 여러 번 일치합니다 (더 넓은 문맥 필요)")
            after = before.replace(e.search, e.replace, 1)
        else:
            loc = _fuzzy_find(before, e.search)
            if not loc:
                raise PatchError(f"SEARCH 블록을 {e.path} 에서 찾지 못했습니다:\n{e.search[:500]}")
            after = before[:loc[0]] + e.replace + before[loc[1]:]
        orig = changes[e.path][0] if e.path in changes else before
        changes[e.path] = (orig, after)

    for path, (_, after) in changes.items():
        t = repo / path
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(after, encoding="utf-8")
    return changes


def unified_diff(changes: dict[str, tuple[str, str]]) -> str:
    out = []
    for path, (before, after) in sorted(changes.items()):
        out.extend(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"a/{path}", tofile=f"b/{path}"))
    return "".join(out)


def scratch_copy(repo: Path) -> Path:
    from ..sandbox.runner import IGNORE
    dst = Path(tempfile.mkdtemp(prefix="autofix-cand-")) / "repo"
    shutil.copytree(repo, dst, ignore=IGNORE)
    return dst
