"""버그셋 v2: 실제 공개 검증 코드(python-stdnum 2.2, LGPL-2.1+)에 기계적 변이를 넣어 만든다.

    python scripts/build_kvalue_v2.py                       # pip 로 sdist 를 받아 해시 확인 후 생성
    python scripts/build_kvalue_v2.py --source /path/to/python-stdnum-2.2

사람이 버그를 고르지 않도록 모든 단계를 코드로 고정한다. 결과를 본 뒤 이 파일을 바꾸면 안 된다.

1. 대상: stdnum/kr/rrn.py, stdnum/kr/brn.py, stdnum/luhn.py
2. 테스트: 원본 저장소의 doctest(모듈 docstring + tests/test_*.doctest)를 예시 하나당 pytest 함수 하나로
   기계적으로 바꾼다. 함수 이름은 test_case_N, 예시 뒤의 주석(# ...)은 지운다(값의 정보가 새지 않게).
3. 변이 연산자(한 번에 하나): 비교 연산자 바꾸기(< <=, > >=, == !=, in / not in), 정수 상수 ±1,
   숫자로만 된 문자열 상수에서 한 글자 빼기, + -, % → //, and / or.
4. 선택 기준(순서대로):
   a. 변이된 모듈이 import 된다
   b. 테스트 중 1개 이상 실패, 1개 이상 통과 (20초 안에 끝남)
   c. 값 의존: 실패한 테스트 중 하나 이상이 기본 탐지기에 걸리는 값(=C2 에서 가려지는 값)을 쓴다
   d. 중복 제거: (모듈, 실패한 테스트 집합)이 같으면 번호가 가장 작은 변이만 남긴다
   e. 표본: random.Random(SEED) 로 모듈마다 최대 PER_MODULE 개
5. 정답(oracle)은 원본 파일이다.
"""

from __future__ import annotations

import argparse
import ast
import doctest
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

SDIST_SHA256 = "e95fcfa858a703d4a40130cb3eaac133c60d8808a7f3c98efeedac968c2479b9"   # python-stdnum 2.2
SEED = 20261212
PER_MODULE = 8
HOLDOUT_SEED = 20261213   # --holdout: v2 에 뽑히지 않은 변이에서 새로 뽑는다 (v2 결과를 본 뒤 추가, kvalue_v2b)
SUBJECTS = {  # 대상 모듈 → (import 경로, 추가 doctest 파일)
    "stdnum/kr/rrn.py": ("stdnum.kr.rrn", "rrn", "tests/test_kr_rrn.doctest"),
    "stdnum/kr/brn.py": ("stdnum.kr.brn", "brn", "tests/test_kr_brn.doctest"),
    "stdnum/luhn.py": ("stdnum.luhn", "luhn", "tests/test_luhn.doctest"),
}
VENDOR = ["stdnum/__init__.py", "stdnum/exceptions.py", "stdnum/util.py", "stdnum/kr/__init__.py",
          "stdnum/kr/rrn.py", "stdnum/kr/brn.py", "stdnum/luhn.py"]
TEST_CMD = "python -m pytest -p no:cacheprovider -q tests"


# ---------------------------------------------------------------- 원본 받기
def fetch_source(dest: Path) -> Path:
    subprocess.run([sys.executable, "-m", "pip", "download", "-q", "--no-deps", "--no-binary", ":all:",
                    "python-stdnum==2.2", "-d", str(dest)], check=True)
    sdist = next(dest.glob("python_stdnum-2.2.tar.gz"))
    digest = hashlib.sha256(sdist.read_bytes()).hexdigest()
    if digest != SDIST_SHA256:
        raise SystemExit(f"sdist 해시가 다릅니다: {digest}")
    with tarfile.open(sdist) as t:
        t.extractall(dest, filter="data")
    return next(p for p in dest.iterdir() if p.is_dir() and p.name.startswith("python_stdnum"))


# ---------------------------------------------------------------- doctest → pytest
_COMMENT = re.compile(r"\s+#.*$")


def _strip_comment(src: str) -> str:
    return _COMMENT.sub("", src.strip()) if src.count("'") % 2 == 0 else src.strip()


def doctest_to_tests(texts: list[str], modname: str, alias: str) -> str:
    """doctest 예시를 test_case_N 함수들로 바꾼다. 모듈 docstring 예시는 alias. 를 붙여 부른다."""
    parser = doctest.DocTestParser()
    cases: list[str] = []
    numbers: list[str] = []
    for kind, text in texts:
        for ex in parser.get_examples(text):
            src = _strip_comment(ex.source)
            if src.startswith(("from ", "import ")):
                continue
            if src.startswith("numbers ="):
                numbers = [ln.strip() for ln in ast.literal_eval(src.split("=", 1)[1].strip()).splitlines()
                           if ln.strip()]
                continue
            if src.startswith("[x for x in numbers"):
                cases += [f"assert {alias}.is_valid({n!r})" for n in numbers]
                continue
            if "\n" in src:
                continue
            if kind == "doc":   # 모듈 docstring 안에서는 함수 이름만 쓴다 → alias. 붙이기
                src = re.sub(r"^(\w+)\(", rf"{alias}.\1(", src)
            want = ex.want.strip()
            if ex.exc_msg is not None or want.startswith("Traceback"):
                exc = re.search(r"^(\w+):", want.splitlines()[-1]).group(1)
                cases.append(f"with pytest.raises({exc}):\n        {src}")
                continue
            try:
                ast.literal_eval(want)
                cases.append(f"assert {src} == {want}")
            except (ValueError, SyntaxError):
                cases.append(f"assert repr({src}) == {want!r}")
    out = ["import pytest  # noqa: F401", "", f"import {modname} as {alias}",
           "from stdnum.exceptions import *  # noqa: F401,F403", ""]
    for i, body in enumerate(cases, 1):
        out += ["", f"def test_case_{i}():", f"    {body}", ""]
    return "\n".join(out)


# ---------------------------------------------------------------- 변이
_CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
             ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                ids.add(id(first.value))
    return ids


def mutants(source: str) -> list[tuple[str, str]]:
    """(설명, 변이된 소스) 목록. 한 줄짜리 노드만, 그 노드의 글자 범위만 바꾼다."""
    tree = ast.parse(source)
    skip = _docstring_nodes(tree)
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for ln in lines:
        offsets.append(offsets[-1] + len(ln))
    out: list[tuple[str, str]] = []

    def replace(node: ast.AST, new: ast.AST, desc: str) -> None:
        if node.lineno != node.end_lineno:
            return
        a = offsets[node.lineno - 1] + node.col_offset
        b = offsets[node.lineno - 1] + node.end_col_offset
        out.append((f"L{node.lineno}: {desc}", source[:a] + ast.unparse(new) + source[b:]))

    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in _CMP_SWAP:
                    new = ast.Compare(node.left, list(node.ops), node.comparators)
                    new.ops[i] = _CMP_SWAP[type(op)]()
                    replace(node, new, f"비교 {type(op).__name__} → {_CMP_SWAP[type(op)].__name__}")
        elif isinstance(node, ast.Constant) and id(node) not in skip:
            if isinstance(node.value, int) and not isinstance(node.value, bool):
                for d in (1, -1):
                    if node.value + d >= 0:
                        replace(node, ast.Constant(node.value + d), f"정수 {node.value} → {node.value + d}")
            elif isinstance(node.value, str) and node.value.isdigit() and len(node.value) >= 2:
                for i in range(len(node.value)):
                    v = node.value[:i] + node.value[i + 1:]
                    replace(node, ast.Constant(v), f"문자열 {node.value!r} → {v!r}")
        elif isinstance(node, ast.BinOp):
            swap = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mod: ast.FloorDiv}.get(type(node.op))
            if swap:
                replace(node, ast.BinOp(node.left, swap(), node.right),
                        f"연산 {type(node.op).__name__} → {swap.__name__}")
        elif isinstance(node, ast.BoolOp):
            swap = ast.Or if isinstance(node.op, ast.And) else ast.And
            replace(node, ast.BoolOp(swap(), node.values), f"논리 {type(node.op).__name__} → {swap.__name__}")
    return out


# ---------------------------------------------------------------- 실행
def run_tests(repo: Path) -> dict[str, str] | None:
    """테스트별 결과 {이름: passed|failed}. import 실패 · 시간 초과면 None."""
    junit = repo / "junit.xml"
    try:
        subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests",
                        f"--junitxml={junit}", "-o", "timeout=5"], cwd=repo, capture_output=True, timeout=20)
    except subprocess.TimeoutExpired:
        return None
    if not junit.is_file():
        return None
    res = {}
    for tc in ET.parse(junit).getroot().iter("testcase"):
        bad = tc.find("failure") is not None or tc.find("error") is not None
        res[tc.get("name")] = "failed" if bad else "passed"
    junit.unlink()
    return res or None


def make_repo(dst: Path, src: Path, test_file: str, test_text: str, override: tuple[str, str] | None) -> None:
    for rel in VENDOR:
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src / rel, dst / rel)
    if override:
        (dst / override[0]).write_text(override[1], encoding="utf-8")
    (dst / "tests").mkdir(exist_ok=True)
    (dst / "tests" / test_file).write_text(test_text, encoding="utf-8")
    (dst / "pytest.ini").write_text("[pytest]\npythonpath = .\n")
    shutil.copy(src / "COPYING", dst / "COPYING")
    (dst / "NOTICE").write_text("stdnum/ 는 python-stdnum 2.2 (LGPL-2.1-or-later, COPYING 참조)에서 가져왔고, "
                                "평가용으로 한 곳을 기계적으로 변이했다. tests/ 는 원본 doctest 에서 생성했다.\n")


def is_value_dependent(test_text: str, failing: set[str]) -> bool:
    from secure_autofix.masking import Masker, TokenVault
    masker = Masker()
    for m in re.finditer(r"def (test_case_\d+)\(\):\n(.*?)(?=\n\n|\Z)", test_text, re.S):
        if m.group(1) in failing and masker.mask(m.group(2), TokenVault()).spans:
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=None, help="압축을 푼 python-stdnum-2.2 폴더 (없으면 pip 로 받음)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--holdout", action="store_true",
                    help="v2 와 같은 후보에서 v2 에 뽑히지 않은 것만, HOLDOUT_SEED 로 뽑아 kvalue_v2b 를 만든다")
    args = ap.parse_args()
    suite = "kvalue_v2b" if args.holdout else "kvalue_v2"
    args.out = args.out or f"benchmarks/repair/{suite}"

    tmp = Path(tempfile.mkdtemp())
    src = Path(args.source) if args.source else fetch_source(tmp)
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    (out / "_oracle").mkdir(parents=True)

    report: dict = {"source": "python-stdnum 2.2", "sdist_sha256": SDIST_SHA256, "seed": SEED,
                    "per_module": PER_MODULE, "modules": {}}
    if args.holdout:
        report["holdout_seed"] = HOLDOUT_SEED
    bugs = []
    for rel, (modname, alias, extra) in SUBJECTS.items():
        original = (src / rel).read_text(encoding="utf-8")
        mod_doc = ast.get_docstring(ast.parse(original)) or ""
        test_text = doctest_to_tests([("doc", mod_doc), ("file", (src / extra).read_text(encoding="utf-8"))],
                                     modname, alias)
        test_file = f"test_{alias}.py"
        base = tmp / f"base_{alias}"
        make_repo(base, src, test_file, test_text, None)
        base_res = run_tests(base)
        assert base_res and all(v == "passed" for v in base_res.values()), f"원본 테스트 실패: {rel}"

        stats = {"tests": len(base_res), "mutants": 0, "a_imports_and_runs": 0, "b_partial_fail": 0,
                 "c_value_dependent": 0, "d_unique": 0, "e_sampled": 0}
        groups: dict[frozenset, tuple[int, str, str]] = {}
        all_m = mutants(original)
        stats["mutants"] = len(all_m)
        for idx, (desc, text) in enumerate(all_m):
            work = tmp / f"m_{alias}_{idx}"
            make_repo(work, src, test_file, test_text, (rel, text))
            res = run_tests(work)
            shutil.rmtree(work, ignore_errors=True)
            if res is None:
                continue
            stats["a_imports_and_runs"] += 1
            failing = {k for k, v in res.items() if v == "failed"}
            if not failing or len(failing) == len(res):
                continue
            stats["b_partial_fail"] += 1
            if not is_value_dependent(test_text, failing):
                continue
            stats["c_value_dependent"] += 1
            groups.setdefault(frozenset(failing), (idx, desc, text))
        uniq = sorted(groups.values())
        stats["d_unique"] = len(uniq)
        picked = sorted(random.Random(SEED).sample(uniq, min(PER_MODULE, len(uniq))))
        if args.holdout:
            rest = [u for u in uniq if u not in picked]
            picked = sorted(random.Random(HOLDOUT_SEED).sample(rest, min(PER_MODULE, len(rest))))
            stats["holdout_pool"] = len(rest)
        stats["e_sampled"] = len(picked)
        report["modules"][rel] = stats
        for idx, desc, text in picked:
            bid = f"{alias}_m{idx:03d}"
            make_repo(out / bid, src, test_file, test_text, (rel, text))
            (out / "_oracle" / f"{bid}.py").write_text(original, encoding="utf-8")
            bugs.append({"id": f"{suite}/{bid}", "path": bid, "target": rel, "oracle": f"_oracle/{bid}.py",
                         "test_cmd": TEST_CMD, "mutation": desc})
    (out / "manifest.json").write_text(json.dumps(
        {"source": "python-stdnum 2.2 (https://pypi.org/project/python-stdnum/2.2/) 기계적 변이",
         "license": "LGPL-2.1-or-later (stdnum/), 각 버그 폴더의 COPYING 참조", "bugs": bugs},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "selection_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"{len(bugs)}개 버그 → {out}")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
