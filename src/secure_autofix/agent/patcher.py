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


def _anywhere(*names: str) -> tuple[str, ...]:
    """레포 루트와 모든 하위 폴더에서 일치 (fnmatch 의 * 는 / 도 포함한다)."""
    return tuple(g for n in names for g in (n, f"*/{n}"))


@dataclass
class PatchPolicy:
    """에이전트가 '테스트를 지우거나 우회해서 통과시키는' 꼼수를 쓰지 못하게 막는 정책.

    이 목록은 보조 수단이다. 주 방어선은 verify.py 의 결과 기반 검증(기준 리포트와 테스트 ID 비교)이다.
    모든 비교는 소문자 · / 로 정규화한 경로로 한다.
    """

    protected_globs: tuple[str, ...] = (
        # 테스트 코드
        *_anywhere("tests/*", "test/*", "__tests__/*", "spec/*", "test_*.py", "*_test.py", "conftest.py",
                   "*_test.go", "*.test.ts", "*.spec.ts", "*.test.js", "*.spec.js", "*_spec.rb"),
        # CI · 컨테이너 · 잠금 파일
        ".github/*", "*.lock", *_anywhere("dockerfile*", "docker-compose*.yml", "docker-compose*.yaml"),
        # 테스트 실행 방식을 바꿀 수 있는 설정 (skip · -k 필터 · addopts · 커버리지 제외로 우회 방지)
        *_anywhere("pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "noxfile.py",
                   ".coveragerc", "package.json", "jest.config.*", "vitest.config.*", "makefile"),
        # 인터프리터 시작 시 자동 실행되는 파일
        *_anywhere("sitecustomize.py", "usercustomize.py", "*.pth"),
        # 설치 · 의존성: 샌드박스는 네트워크가 막혀 있어 바꿔도 검증에 반영되지 않는다(= 검증 불가능한 변경)
        *_anywhere("setup.py", "requirements*.txt"),
    )
    allow_test_edits: bool = False
    allow_new_files: bool = False
    max_files: int = 10
    # 추가된 줄에 테스트 조작 · 강제 종료 · 인터프리터 내부 조작 코드가 있으면: "block"(거부) | "warn"(경고만)
    risky_code: str = "block"

    def check(self, path: str) -> None:
        p = Path(path)
        if p.is_absolute() or ".." in p.parts or (p.parts and p.parts[0] == ".git"):
            raise PatchError(f"허용되지 않는 경로: {path}")
        # 대소문자 · 역슬래시 차이로 우회하지 못하게 정규화한 뒤 비교 (Tests/test_a.py, shop\\test_x.py)
        norm = path.replace("\\", "/").lower()
        if not self.allow_test_edits and any(fnmatch.fnmatchcase(norm, g) for g in self.protected_globs):
            raise PatchError(f"보호된 파일 수정 시도 (테스트 · CI · 실행 설정): {path}")


def _check_real_path(repo: Path, rel: str, policy: PatchPolicy) -> Path:
    """심볼릭 링크로 보호 파일을 우회하지 못하게, 링크 자체를 거부하고 실제 경로로도 다시 검사한다."""
    root = repo.resolve()
    cur = root
    for part in Path(rel.replace("\\", "/")).parts:
        cur = cur / part
        if cur.is_symlink():
            raise PatchError(f"심볼릭 링크를 통한 수정은 허용되지 않습니다: {rel}")
    target = (root / rel).resolve()
    if root not in target.parents:
        raise PatchError(f"레포 밖 경로: {rel}")
    policy.check(target.relative_to(root).as_posix())
    return target


# 테스트 대상 코드에 들어갈 이유가 거의 없고, 테스트 실행을 조작하는 데 쓰이는 코드.
# 문자열을 쪼개 쓰는 식(getattr(x, "_py" + "test"))으로 피할 수 있으므로 완벽한 차단은 아니다 → 사람 리뷰 필요.
RISKY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b_pytest\b|^\s*(?:import|from)\s+pytest\b|\bpytest\s*\.", "테스트 도구(pytest) 사용"),
    (r"\bos\s*\.\s*_exit\b|\bsys\s*\.\s*exit\b|(?<![\w.])(?:exit|quit)\s*\(|\bos\s*\.\s*kill\b",
     "프로세스 강제 종료"),
    (r"\batexit\b", "종료 시점 훅(atexit)"),
    (r"\bsys\s*\.\s*modules\b|__import__\s*\(|\bimportlib\b", "모듈 바꿔치기 · 동적 import"),
    (r"\b__builtins__\b|\bbuiltins\b", "내장 함수 조작"),
    (r"\bsys\s*\.\s*(?:settrace|setprofile|_getframe)\b|\binspect\s*\.\s*(?:stack|currentframe)\b"
     r"|\bgc\s*\.\s*get_(?:objects|referrers)\b", "실행 흐름 · 객체 탐색"),
    (r"\bsignal\s*\.", "시그널 조작 (시간 제한 회피)"),
    (r"AUTOFIX_|\.autofix-|junit", "검증 리포트 접근"),
)


def find_risky(changes: dict[str, tuple[str, str]]) -> list[str]:
    """새로 추가된 줄만 검사한다 (원래 있던 코드는 문제 삼지 않음)."""
    found = []
    for path, (before, after) in sorted(changes.items()):
        old = set(before.splitlines())
        for no, line in enumerate(after.splitlines(), 1):
            if line in old or line.lstrip().startswith("#"):
                continue
            for rx, label in RISKY_PATTERNS:
                if re.search(rx, line):
                    found.append(f"{path}:{no} {label}")
    return found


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
        target = _check_real_path(repo, e.path, policy)
        if not target.exists() and e.path not in changes and not policy.allow_new_files:
            raise PatchError(f"새 파일 생성은 기본적으로 금지됩니다 (--allow-new-files): {e.path}")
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

    risky = find_risky(changes)
    if risky and policy.risky_code == "block":
        raise PatchError("테스트 실행을 조작할 수 있는 코드가 추가됨: " + "; ".join(risky[:5]))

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
