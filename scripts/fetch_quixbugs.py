"""QuixBugs(MIT 라이선스) Python 버그를 내려받아 버그마다 독립된 레포 폴더로 만든다.

    python scripts/fetch_quixbugs.py                       # 기본 선택 목록
    python scripts/fetch_quixbugs.py --programs gcd,sqrt   # 원하는 것만

결과
  benchmarks/repair/quixbugs/<버그>/        : 버그 있는 코드 + 테스트 (에이전트가 고칠 레포)
  benchmarks/repair/quixbugs/_oracle/<버그>.py : 정답 코드 (평가 하네스 점검용 oracle 모드에서만 사용,
                                              버그 폴더 밖에 두어 에이전트 컨텍스트에 들어가지 않음)
  benchmarks/repair/quixbugs/manifest.json   : eval_repair.py 입력

내려받은 코드는 레포에 커밋하지 않는다 (.gitignore). 출처 · 라이선스는 manifest 에 기록한다.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = "https://github.com/jkoppel/QuixBugs"
COMMIT = "4257f44b0ff1181dedaedee6a447e133219fcebf"   # 재현성을 위해 커밋 고정
DEFAULT = ["bucketsort", "find_first_in_sorted", "find_in_sorted", "flatten", "gcd", "get_factors",
           "hanoi", "is_valid_parenthesization", "kheapsort", "lis", "max_sublist_sum", "next_palindrome",
           "pascal", "possible_change", "quicksort", "sieve", "sqrt", "to_base", "wrap", "levenshtein"]
TEST_CMD = "python -m pytest -p no:cacheprovider -q python_testcases"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="benchmarks/repair/quixbugs")
    ap.add_argument("--programs", default=",".join(DEFAULT))
    ap.add_argument("--source", default=None, help="이미 받아둔 QuixBugs 폴더 (없으면 git clone)")
    args = ap.parse_args()

    tmp = None
    if args.source:
        src = Path(args.source)
    else:
        tmp = Path(tempfile.mkdtemp())
        src = tmp / "quixbugs"
        subprocess.run(["git", "clone", "-q", REPO, str(src)], check=True)
        subprocess.run(["git", "-C", str(src), "checkout", "-q", COMMIT], check=True)

    out = Path(args.out)
    (out / "_oracle").mkdir(parents=True, exist_ok=True)
    bugs = []
    for name in [p.strip() for p in args.programs.split(",") if p.strip()]:
        prog = src / "python_programs" / f"{name}.py"
        test = src / "python_testcases" / f"test_{name}.py"
        correct = src / "correct_python_programs" / f"{name}.py"
        if not (prog.is_file() and test.is_file() and correct.is_file()):
            print(f"건너뜀 (파일 없음): {name}", file=sys.stderr)
            continue
        d = out / name
        shutil.rmtree(d, ignore_errors=True)
        (d / "python_programs").mkdir(parents=True)
        (d / "python_testcases").mkdir()
        shutil.copy(prog, d / "python_programs" / prog.name)
        shutil.copy(src / "python_programs" / "node.py", d / "python_programs" / "node.py")
        (d / "python_programs" / "__init__.py").write_text("")
        shutil.copy(test, d / "python_testcases" / test.name)
        for helper in ("load_testdata.py", "node.py"):
            shutil.copy(src / "python_testcases" / helper, d / "python_testcases" / helper)
        js = src / "json_testcases" / f"{name}.json"
        if js.is_file():
            (d / "json_testcases").mkdir()
            shutil.copy(js, d / "json_testcases" / js.name)
        shutil.copy(src / "conftest.py", d / "conftest.py")
        (d / "pytest.ini").write_text("[pytest]\npythonpath = . python_testcases\n")
        fixed = correct.read_text(encoding="utf-8").replace("correct_python_programs", "python_programs")
        (out / "_oracle" / f"{name}.py").write_text(fixed, encoding="utf-8")
        bugs.append({"id": f"quixbugs/{name}", "path": name, "test_cmd": TEST_CMD,
                     "target": f"python_programs/{name}.py", "oracle": f"_oracle/{name}.py"})

    (out / "manifest.json").write_text(json.dumps(
        {"source": REPO, "commit": COMMIT, "license": "MIT (Copyright 2017-2019 James Koppel)", "bugs": bugs},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(bugs)}개 버그 → {out}/manifest.json")
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
