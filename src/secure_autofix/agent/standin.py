"""대역 검사 (stand-in check).

범례를 "공개해도 되는 것 목록"으로 삼고, 실패한 테스트를 **대역 값**(범례 속성만 같고 나머지는 무작위인 가짜 값)으로
샌드박스에서 다시 돌린다. 진짜 실행과 비교해 진짜 값에 따라 바뀐 로그 구간을 가린다. 대역 값은 밖으로 나가지 않는다.

명세: docs/prereg/2026-12-15-standin-check.md "방법". 명세를 바꾸려면 새 사전 등록 문서가 필요하다.

주장의 형태: "대역 N번 실행에서 진짜 값에 따라 바뀌는 것이 관측되지 않은 부분만 보냈다." 보장이 아니다.
출력이 진짜와 같을 확률이 p인 누출은 k번 모두 같게 나와 놓칠 확률이 p^k 다.
"""

from __future__ import annotations

import ast
import difflib
import logging
import random
import re
import shutil
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..masking.legend import _KR_SECOND_LEVEL, describe
from ..masking.masker import TOKEN_RE, Masker, value_occurrences
from ..masking.vault import TokenVault

log = logging.getLogger("secure_autofix.standin")

DERIVED_MARK = "[LOG_{n}]"
VARIES_MARK = "[VARIES]"
NOTE = ("(secure-autofix stand-in check: {d} log span(s) that changed when redacted inputs were replaced with "
        "stand-in values are shown as [LOG_n]; {u} span(s) that change between identical runs are shown as "
        "[VARIES]. Do not copy these markers into code.)")
FALLBACK_NOTE = ("(secure-autofix stand-in check: the failure did not reproduce with stand-in values, so the log "
                 "details are withheld. Failing tests:)")

MAX_TRIES = 20000          # 대역 하나를 찾는 최대 시도
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 2000

# 이름 대역에 쓰는 흔한 음절 (가짜 이름용)
_SYLLABLES = ("김이박최정강조윤장임한오서신권황안송류홍전고문양손배백허남심노곽성차주우구민유진지엄채원천방공현함"
              "변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉수영호재준혜희서윤아하나")

# run(workdir) → (스크럽한 출력, 실패한 테스트 ID 집합 또는 None, 종료 코드)
Runner = Callable[[Path], tuple[str, "frozenset[str] | None", int]]


@dataclass
class StandinReport:
    rounds: int = 0                 # 비교에 쓴(같은 실패를 낸) 대역 실행 수
    level: str = "full"
    values: int = 0                 # 대역으로 바꾼 값 수
    unchecked: list[str] = field(default_factory=list)   # 대역을 못 만든 값의 엔티티 (값은 기록하지 않음)
    diverged: int = 0               # 실패한 테스트가 달라져 버린 대역 실행 수
    derived_spans: int = 0          # [LOG_n] 으로 가린 구간 수
    unstable_spans: int = 0         # [VARIES] 로 가린 구간 수
    runs: int = 0                   # 검사에 쓴 샌드박스 실행 수 (잡음 확인 포함)
    seconds: float = 0.0
    verdict: str = "skipped"        # checked | partial | fallback | skipped

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StandinResult:
    text: str
    report: StandinReport


# ── 대역 만들기 ────────────────────────────────────────────────────────────────

def _is_hangul(ch: str) -> bool:
    return "가" <= ch <= "힣"


def _public_positions(entity: str, value: str, level: str) -> set[int]:
    """범례가 공개하는 글자 위치(그대로 둔다). 구분자 같은 글자 · 숫자가 아닌 문자는 _scramble 이 알아서 둔다."""
    keep: set[int] = set()
    if entity == "PHONE":
        digits = re.sub(r"\D", "", value)
        if len(digits) >= 8:
            intl = value.lstrip().startswith("+") or (digits.startswith("82") and len(digits) >= 11)
            national = "0" + digits[2:] if intl else digits
            prefix = "070" if national.startswith("070") else "02" if national.startswith("02") else national[:3]
            public = (2 + len(prefix) - 1) if intl else len(prefix)
            seen = 0
            for i, ch in enumerate(value):
                if ch.isdigit():
                    seen += 1
                    if seen <= public:
                        keep.add(i)
    elif entity == "EMAIL" and level == "full" and "@" in value:
        at = value.index("@")
        labels = value[at + 1:].split(".")
        n = 2 if len(labels) >= 3 and labels[-2].lower() in _KR_SECOND_LEVEL else 1
        tld = ".".join(labels[-n:])
        keep.update(range(len(value) - len(tld), len(value)))
    return keep


def _scramble(value: str, keep: set[int], rng: random.Random) -> str:
    out = []
    for i, ch in enumerate(value):
        if i in keep:
            out.append(ch)
        elif ch.isdigit() and ch.isascii():
            out.append(rng.choice("0123456789"))
        elif ch.isascii() and ch.isalpha():
            out.append(rng.choice("abcdefghijklmnopqrstuvwxyz") if ch.islower()
                       else rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        elif _is_hangul(ch):
            out.append(rng.choice(_SYLLABLES))
        else:
            out.append(ch)
    return "".join(out)


def make_standin(entity: str, value: str, level: str, rng: random.Random, max_tries: int = MAX_TRIES) -> str | None:
    """범례 한 줄이 진짜 값과 똑같은 무작위 값. 못 찾으면 None ("검사 못 함")."""
    target = describe(entity, value, level)
    keep = _public_positions(entity, value, level)
    for _ in range(max_tries):
        cand = _scramble(value, keep, rng)
        if cand != value and describe(entity, cand, level) == target:
            return cand
    return None


def _eligible(ch: str) -> bool:
    return (ch.isascii() and (ch.isdigit() or ch.isalpha())) or _is_hangul(ch)


def make_standins(values: Iterable[tuple[str, str]], level: str, rng: random.Random,
                  max_tries: int = MAX_TRIES) -> tuple[list[tuple[str, str, str]], set[str]]:
    """여러 값의 대역을 한 번에 만든다. 숨긴 글자열이 같은 값끼리는 같은 대역 글자를 쓴다.
    반환: ([(엔티티, 진짜, 대역)], 대역을 못 만든 엔티티). 긴 값부터 정렬해 돌려준다."""
    groups: dict[str, list[tuple[str, str, list[int]]]] = {}
    # 정렬해서 돈다: 집합 순서는 프로세스마다 달라(문자열 해시 무작위화) seed 를 줘도 대역이 달라진다
    for entity, value in sorted(values):
        keep = _public_positions(entity, value, level)
        pos = [i for i, ch in enumerate(value) if i not in keep and _eligible(ch)]
        # 영문은 소문자로 묶는다: 대소문자만 다른 값(Kim.Park@… 와 kim.park@…)도 같은 대역을 쓰고,
        # 각 값의 원래 대소문자 자리는 그대로 둔다
        key = "".join(value[i].lower() if value[i].isascii() else value[i] for i in pos)
        if key:   # 숨긴 글자가 없으면 범례가 전부 공개한 값 → 바꿀 것이 없다
            groups.setdefault(key, []).append((entity, value, pos))
    mapping: list[tuple[str, str, str]] = []
    unchecked: set[str] = set()
    for key, members in groups.items():
        found: list[tuple[str, str, str]] | None = None
        for _ in range(max_tries):
            new_key = _scramble(key, set(), rng)
            built = []
            for entity, value, pos in members:
                chars = list(value)
                for i, ch in zip(pos, new_key, strict=True):
                    chars[i] = ch.upper() if value[i].isupper() else ch
                cand = "".join(chars)
                if cand == value or describe(entity, cand, level) != describe(entity, value, level):
                    break
                built.append((entity, value, cand))
            else:
                found = built
                break
        if found is None:
            unchecked.update(e for e, _, _ in members)
        else:
            mapping.extend(found)
    return sorted(mapping, key=lambda m: -len(m[1])), unchecked


# ── 레포 안의 값 찾기 · 바꾸기 ──────────────────────────────────────────────────

def _text_files(root: Path) -> Iterable[tuple[Path, str]]:
    count = 0
    for p in sorted(root.rglob("*")):
        if count >= MAX_FILES:
            return
        if not p.is_file() or p.is_symlink() or p.stat().st_size > MAX_FILE_BYTES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        count += 1
        yield p, text


def repo_values(repo: Path, masker: Masker) -> set[tuple[str, str]]:
    """레포 텍스트 파일에서 탐지기가 찾은 (엔티티, 값)."""
    found: set[tuple[str, str]] = set()
    for _, text in _text_files(repo):
        for s in masker.detect(text):
            if not TOKEN_RE.fullmatch(s.value):
                found.add((s.entity, s.value))
    return found


def _replace_value(text: str, entity: str, value: str, standin: str) -> str:
    if len(value) >= 4:
        return text.replace(value, standin)
    spans = value_occurrences(text, value, entity)
    for i, j in reversed(spans):
        text = text[:i] + standin + text[j:]
    return text


def _is_test_file(p: Path) -> bool:
    return p.suffix == ".py" and (p.name.startswith("test_") or p.name.endswith("_test.py"))


def passing_test_ranges(repo: Path, results: dict[str, str] | None) -> dict[Path, list[tuple[int, int]]]:
    """진짜 실행에서 **통과한** 테스트 함수의 글자 범위(데코레이터 포함). 파일 상대 경로 → [(시작, 끝)].
    통과한 테스트는 pytest 로그에 아무것도 찍지 않으므로 그 안의 값은 대역으로 바꾸지 않는다.
    (바꾸면 입력과 기대값의 관계가 깨져 통과하던 테스트가 실패하고, 같은 실패를 비교할 수 없게 된다)"""
    if not results:
        return {}
    out: dict[Path, list[tuple[int, int]]] = {}
    for path, text in _text_files(repo):
        if not _is_test_file(path):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        rel = path.relative_to(repo)
        module = ".".join(rel.with_suffix("").parts)
        starts = [0]
        for line in text.splitlines(keepends=True):
            starts.append(starts[-1] + len(line))
        ranges = []
        for node, owner in _test_functions(tree):
            prefix = f"{module}.{owner}::" if owner else f"{module}::"
            statuses = [st for tid, st in results.items()
                        if tid == prefix + node.name or tid.startswith(prefix + node.name + "[")]
            if statuses and all(st == "passed" for st in statuses):
                first = min([node.lineno] + [d.lineno for d in node.decorator_list])
                ranges.append((starts[first - 1], starts[min(node.end_lineno or first, len(starts) - 1)]))
        if ranges:
            out[rel] = ranges
    return out


def _test_functions(tree: ast.Module):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            yield node, ""
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test"):
                    yield sub, node.name


def _occurrences(text: str, entity: str, value: str) -> list[tuple[int, int]]:
    if len(value) >= 4:
        out, start = [], 0
        while (i := text.find(value, start)) != -1:
            out.append((i, i + len(value)))
            start = i + len(value)
        return out
    return value_occurrences(text, value, entity)


def only_outside(repo: Path, values: set[tuple[str, str]],
                 inside: dict[Path, list[tuple[int, int]]]) -> set[tuple[str, str]]:
    """inside(통과한 테스트 범위) 밖에서 한 번이라도 나오거나, 레포 파일에 없는 값만 남긴다."""
    if not inside:
        return values
    texts = {p.relative_to(repo): t for p, t in _text_files(repo)}
    keep = set()
    for entity, value in values:
        seen_inside = seen_outside = False
        for rel, text in texts.items():
            ranges = inside.get(rel, [])
            for i, j in _occurrences(text, entity, value):
                if any(a <= i and j <= b for a, b in ranges):
                    seen_inside = True
                else:
                    seen_outside = True
        if seen_outside or not seen_inside:
            keep.add((entity, value))
    return keep


def substitute(root: Path, mapping: list[tuple[str, str, str]],
               protected: dict[Path, list[tuple[int, int]]] | None = None) -> None:
    """root 안의 텍스트 파일에서 진짜 값을 대역으로 바꾼다. mapping: (엔티티, 진짜, 대역), 긴 값부터.
    protected: 파일 상대 경로 → 바꾸지 않을 글자 범위 (통과한 테스트 함수)."""
    protected = protected or {}
    for p, text in _text_files(root):
        keep = sorted(protected.get(p.relative_to(root), []))
        pieces, cursor = [], 0
        for a, b in keep:                       # 보호 범위 밖 조각만 바꾼다
            pieces.append((text[cursor:a], True))
            pieces.append((text[a:b], False))
            cursor = b
        pieces.append((text[cursor:], True))
        new_parts = []
        for chunk, change in pieces:
            if change:
                for entity, value, standin in mapping:
                    chunk = _replace_value(chunk, entity, value, standin)
            new_parts.append(chunk)
        new = "".join(new_parts)
        if new != text:
            p.write_text(new, encoding="utf-8")


# ── 로그 비교 ──────────────────────────────────────────────────────────────────

# 공백 덩어리도 비교한다: pytest 의 차이 표시 줄(`?    ^`)처럼 공백 길이에 값의 정보가 담길 수 있다
_WORD = re.compile(r"\s+|\S+")


def _words(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group()) for m in _WORD.finditer(text)]


def _prefix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[n] == b[n]:
        n += 1
    return n


def changed_words(real: str, other: str) -> dict[int, tuple[int, int]]:
    """real 의 단어(공백 덩어리 포함) 번호 → (앞에서 같은 글자 수, 뒤에서 같은 글자 수). other 와 달라진 것만."""
    a, b = _words(real), _words(other)
    sm = difflib.SequenceMatcher(None, [w for *_, w in a], [w for *_, w in b], autojunk=False)
    out: dict[int, tuple[int, int]] = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("equal", "insert"):
            continue
        for k, i in enumerate(range(i1, i2)):
            w = a[i][2]
            if tag == "replace" and (i2 - i1) == (j2 - j1):
                o = b[j1 + k][2]
                p = _prefix(w, o)
                q = _prefix(w[p:][::-1], o[p:][::-1])
                # 앞뒤를 빼고 진짜 쪽에 남는 글자가 없으면(대역 쪽에만 글자가 끼어든 경우) 단어 전체를 가린다
                out[i] = (p, q) if len(w) - p - q > 0 else (0, 0)
            else:
                out[i] = (0, 0)
    return out


def _merge(acc: dict[int, tuple[int, int]], new: dict[int, tuple[int, int]]) -> None:
    for i, (p, q) in new.items():
        if i in acc:
            acc[i] = (min(acc[i][0], p), min(acc[i][1], q))
        else:
            acc[i] = (p, q)


def apply_marks(real: str, derived: dict[int, tuple[int, int]],
                unstable: dict[int, tuple[int, int]]) -> tuple[str, int, int]:
    """가릴 구간을 표시로 바꾼다. 같은 글자는 같은 [LOG_n]. 반환: (글, 파생 구간 수, 잡음 구간 수)."""
    words = _words(real)
    numbering: dict[str, int] = {}
    out, cursor, n_derived, n_unstable = [], 0, 0, 0
    for i, (s, e, _w) in enumerate(words):
        if i not in derived and i not in unstable:
            continue
        cuts = [c for c in (derived.get(i), unstable.get(i)) if c is not None]
        p, q = min(c[0] for c in cuts), min(c[1] for c in cuts)
        a, b = s + p, e - q
        if a >= b:
            a, b = s, e
        if i in unstable:
            mark = VARIES_MARK
            n_unstable += 1
        else:
            secret = real[a:b]
            numbering.setdefault(secret, len(numbering) + 1)
            mark = DERIVED_MARK.format(n=numbering[secret])
            n_derived += 1
        out.append(real[cursor:a])
        out.append(mark)
        cursor = b
    out.append(real[cursor:])
    return "".join(out), n_derived, n_unstable


# ── 검사 ───────────────────────────────────────────────────────────────────────

class StandinCheck:
    def __init__(self, rounds: int = 3, level: str = "full", seed: int | None = None):
        if rounds < 1:
            raise ValueError("rounds 는 1 이상")
        if level not in ("full", "shape"):
            raise ValueError("level 은 full 또는 shape")
        self.rounds = rounds
        self.level = level
        self.rng = random.Random(seed)

    def check(self, repo: Path, real_output: str, real_failing: frozenset[str] | None, real_exit: int,
              run: Runner, vault: TokenVault, masker: Masker,
              extra_values: Iterable[tuple[str, str]] = (),
              real_results: dict[str, str] | None = None) -> StandinResult:
        """real_results: 진짜 실행의 테스트 ID → 상태. 있으면 통과한 테스트 함수 안의 값은 바꾸지 않는다."""
        t0 = time.perf_counter()
        rep = StandinReport(level=self.level)
        values = {(e, v) for e, v in vault.known_values()} | set(extra_values) | repo_values(repo, masker)
        values = {(e, v) for e, v in values if v and not TOKEN_RE.fullmatch(v)}
        if not values:
            rep.seconds = round(time.perf_counter() - t0, 2)
            return StandinResult(real_output, rep)
        rep.values = len(values)

        # 잡음 확인: 진짜 값으로 한 번 더
        noise_out, _, _ = run(repo)
        rep.runs += 1
        unstable = changed_words(real_output, noise_out)

        derived: dict[int, tuple[int, int]] = {}
        unchecked: set[str] = set()
        # 통과한 테스트 함수 안에만 나오는 값은 로그에 영향을 줄 수 없다 → 바꾸지 않는다.
        # 그 밖에 한 번이라도 나오는 값은 어디서든(통과한 테스트 안 포함) 같은 대역으로 바꿔 관계를 지킨다
        values = only_outside(repo, values, passing_test_ranges(repo, real_results))
        tries = 0
        while rep.rounds < self.rounds and tries < 3 * self.rounds:
            tries += 1
            mapping, missed = make_standins(values, self.level, self.rng)
            unchecked |= missed
            work = _copy(repo)
            try:
                substitute(work, mapping)
                out, failing, code = run(work)
            finally:
                shutil.rmtree(work.parent, ignore_errors=True)
            rep.runs += 1
            same = failing == real_failing if (failing is not None and real_failing is not None) \
                else code == real_exit
            if not same:
                rep.diverged += 1
                continue
            # 로그에 그대로 찍힌 대역 값은 진짜 값으로 되돌린다 (직접 등장은 마스커가 토큰으로 가린다)
            for _, value, standin in sorted(mapping, key=lambda m: -len(m[2])):
                out = out.replace(standin, value)
            _merge(derived, changed_words(real_output, out))
            rep.rounds += 1

        rep.unchecked = sorted(unchecked)
        rep.seconds = round(time.perf_counter() - t0, 2)
        if rep.rounds == 0:
            rep.verdict = "fallback"
            ids = sorted(real_failing) if real_failing else []
            text = FALLBACK_NOTE + "\n" + ("\n".join(f"FAILED {t}" for t in ids) or f"(exit code {real_exit})")
            return StandinResult(text, rep)
        text, rep.derived_spans, rep.unstable_spans = apply_marks(real_output, derived, unstable)
        if rep.derived_spans or rep.unstable_spans:
            text = NOTE.format(d=rep.derived_spans, u=rep.unstable_spans) + "\n" + text
        rep.verdict = "partial" if unchecked else "checked"
        return StandinResult(text, rep)


def _copy(repo: Path) -> Path:
    from .patcher import scratch_copy
    return scratch_copy(repo)


def failing_ids(report) -> frozenset[str] | None:
    """TestReport → 실패 · 오류 테스트 ID 집합. 리포트가 없으면 None."""
    if report is None:
        return None
    return frozenset(t for t, st in report.results.items() if st in ("failed", "error"))
