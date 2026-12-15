"""대역 검사 단위 · 통합 테스트.

사전 등록(docs/prereg/2026-12-15-standin-check.md)에 따라 benchmarks/leak 의 시험 케이스와 **다른 예시**만 쓴다.
"""

import random
import textwrap

import pytest

from secure_autofix.agent import RepairAgent
from secure_autofix.agent.standin import (
    DERIVED_MARK,
    VARIES_MARK,
    StandinCheck,
    apply_marks,
    changed_words,
    make_standin,
)
from secure_autofix.llm import ScriptedLLM
from secure_autofix.masking.legend import describe
from secure_autofix.proxy import SecureGateway
from secure_autofix.sandbox import LocalSandbox


@pytest.mark.parametrize("entity,value", [
    ("PHONE", "010-2468-1357"),            # pii-ok 가짜
    ("PHONE", "031-765-4321"),             # pii-ok 가짜
    ("RRN", "020315-4123456"),             # pii-ok 가짜
    ("CARD", "5555 5555 5555 4444"),       # pii-ok 공개 테스트 번호
    ("EMAIL", "minji.park@corp.or.kr"),    # pii-ok 가짜
    ("NAME", "박민지"),                     # pii-ok 가짜
    ("BRN", "220-81-62517"),               # pii-ok 가짜
])
@pytest.mark.parametrize("level", ["full", "shape"])
def test_standin_matches_legend_line_and_differs(entity, value, level):
    rng = random.Random(7)
    for _ in range(5):
        s = make_standin(entity, value, level, rng)
        assert s is not None and s != value
        assert describe(entity, s, level) == describe(entity, value, level)


def test_standin_keeps_public_prefix_only():
    rng = random.Random(3)
    s = make_standin("PHONE", "031-765-4321", "full", rng)  # pii-ok
    assert s.startswith("031-") and len(s) == len("031-765-4321")  # pii-ok


def test_changed_words_keeps_common_edges_and_masks_middle():
    real = "E   got 'ID-48213-X' expected 'y'"
    other = "E   got 'ID-90577-X' expected 'y'"
    d = changed_words(real, other)
    text, n_derived, n_unstable = apply_marks(real, d, {})
    assert text == "E   got 'ID-" + DERIVED_MARK.format(n=1) + "-X' expected 'y'" and (n_derived, n_unstable) == (1, 0)


def test_insertion_masks_whole_word():
    """대역 쪽에만 글자가 끼어든 경우(길이가 달라짐)도 진짜 값에 따라 바뀐 것이다."""
    d = changed_words("count 7 items", "count 17 items")
    assert apply_marks("count 7 items", d, {})[0] == "count " + DERIVED_MARK.format(n=1) + " items"


def test_noise_is_marked_varies():
    real, again = "1 failed in 0.41s", "1 failed in 0.47s"
    text, _, n_unstable = apply_marks(real, {}, changed_words(real, again))
    assert text == "1 failed in 0.4" + VARIES_MARK + "s" and n_unstable == 1


SRC = '''\
def label(phone):
    """버그: 빗금으로 구분한다."""
    digits = phone.replace("-", "")
    return digits[:3] + "/" + digits[3:7] + "/" + digits[7:]


def count(phone):
    return "digits=" + str(sum(c.isdigit() for c in phone))
'''

TESTS = '''\
from app import count, label

CONTACT = {"phone": "010-2468-1357"}  # pii-ok 가짜


def test_label():
    assert label(CONTACT["phone"]) == "010-2468-1357"


def test_count():
    assert count(CONTACT["phone"]) == "digits=10"
'''

FIX = textwrap.dedent('''\
    ## ANALYSIS
    label joins with slashes; use hyphens.

    ### FILE: app.py
    <<<<<<< SEARCH
        return digits[:3] + "/" + digits[3:7] + "/" + digits[7:]
    =======
        return digits[:3] + "-" + digits[3:7] + "-" + digits[7:]
    >>>>>>> REPLACE
''')


@pytest.fixture
def dotted_repo(tmp_path):
    repo = tmp_path / "dotted"
    (repo / "tests").mkdir(parents=True)
    (repo / "app.py").write_text(SRC, encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text(TESTS, encoding="utf-8")
    return repo


def test_repair_with_standin_hides_derived_digits(dotted_repo):
    llm = ScriptedLLM([FIX])
    agent = RepairAgent(SecureGateway(llm, legend=True), LocalSandbox(),
                        "python -m pytest -p no:cacheprovider -q tests", max_attempts=1,
                        standin=StandinCheck(rounds=2, level="full", seed=11))
    result = agent.run(dotted_repo)
    outbound = "\n".join(m["content"] for call in llm.calls for m in call)
    assert "010/2468/1357" not in outbound and "2468/1357" not in outbound   # pii-ok 파생 값이 나가지 않았다
    assert "[LOG_" in outbound                                               # 가린 표시가 있다
    assert "digits=11" in outbound                                           # 범례가 알려 주는 길이는 남는다
    rep = result.standin[0]
    assert rep["verdict"] == "checked" and rep["rounds"] == 2 and rep["derived_spans"] >= 1
    # test_count 는 진짜와 대역에서 똑같이 실패한다 (길이만 보므로) → 같은 실패로 인정된다
    assert rep["diverged"] == 0


def test_without_standin_derived_digits_leak(dotted_repo):
    """비교용: 대역 검사를 끄면 탐지기는 빗금으로 구분한 번호를 놓친다 (이 테스트가 깨지면 탐지기가 좋아진 것)."""
    llm = ScriptedLLM([FIX])
    RepairAgent(SecureGateway(llm, legend=True), LocalSandbox(),
                "python -m pytest -p no:cacheprovider -q tests", max_attempts=1).run(dotted_repo)
    outbound = "\n".join(m["content"] for call in llm.calls for m in call)
    assert "2468/1357" in outbound   # pii-ok


def test_fallback_when_failure_does_not_reproduce(tmp_path):
    """진짜 값에서만 실패하는 테스트(값 자체를 비교)는 대역에서 실패가 재현되지 않는다 → 실패 목록만 보낸다."""
    repo = tmp_path / "exact"
    (repo / "tests").mkdir(parents=True)
    (repo / "app.py").write_text("def ok(p):\n    return not p.endswith('1357')\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text(
        'from app import ok\n\n\ndef test_ok():\n    assert ok("010-2468-1357")  # pii-ok\n', encoding="utf-8")
    llm = ScriptedLLM(["## ANALYSIS\nno idea\n"])
    result = RepairAgent(SecureGateway(llm, legend=True), LocalSandbox(),
                         "python -m pytest -p no:cacheprovider -q tests", max_attempts=1,
                         standin=StandinCheck(rounds=2, level="full", seed=5)).run(repo)
    assert result.standin[0]["verdict"] == "fallback" and result.standin[0]["diverged"] == 6
    outbound = "\n".join(m["content"] for call in llm.calls for m in call)
    assert "FAILED tests/test_app.py::test_ok" in outbound or "test_ok" in outbound


def test_whitespace_positions_are_compared():
    """pytest 차이 표시 줄의 공백 길이(어디가 다른지)도 값에 따라 바뀔 수 있다."""
    real, other = "?    ^\nend", "?  ^\nend"
    text = apply_marks(real, changed_words(real, other), {})[0]
    assert text != real and text.endswith("^\nend")


def test_related_values_share_standins():
    """숨긴 글자열이 같은 값(형식 · 대소문자만 다름)은 같은 대역을 써서 입력-기대값 관계가 유지된다."""
    from secure_autofix.agent.standin import make_standins
    vals = {("PHONE", "01098765432"), ("PHONE", "010-9876-5432"),                  # pii-ok 가짜
            ("EMAIL", "Jiwoo.Han@corp.or.kr"), ("EMAIL", "jiwoo.han@corp.or.kr")}  # pii-ok 가짜
    mapping, unchecked = make_standins(vals, "full", random.Random(2))
    m = {v: s for _, v, s in mapping}
    assert not unchecked
    assert m["010-9876-5432"].replace("-", "") == m["01098765432"]  # pii-ok
    assert m["Jiwoo.Han@corp.or.kr"].lower() == m["jiwoo.han@corp.or.kr"]  # pii-ok
    assert m["Jiwoo.Han@corp.or.kr"][0].isupper() and m["jiwoo.han@corp.or.kr"][0].islower()  # pii-ok


def test_values_only_in_passing_tests_are_kept(tmp_path):
    from secure_autofix.agent.standin import only_outside, passing_test_ranges
    repo = tmp_path / "r"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_x.py").write_text(
        'SHARED = "010-1111-2222"  # pii-ok\n\n\n'
        'def test_pass():\n    assert f("010-3333-4444") and SHARED\n\n\n'   # pii-ok
        'def test_fail():\n    assert f("010-5555-6666")\n', encoding="utf-8")   # pii-ok
    results = {"tests.test_x::test_pass": "passed", "tests.test_x::test_fail": "failed"}
    vals = {("PHONE", "010-1111-2222"), ("PHONE", "010-3333-4444"), ("PHONE", "010-5555-6666")}  # pii-ok
    kept = only_outside(repo, vals, passing_test_ranges(repo, results))
    assert kept == {("PHONE", "010-1111-2222"), ("PHONE", "010-5555-6666")}  # pii-ok


def test_standins_are_reproducible_across_processes():
    """같은 seed 면 다른 프로세스(다른 해시 무작위화)에서도 같은 대역이 나온다."""
    import os
    import subprocess
    import sys
    code = ("import random; from secure_autofix.agent.standin import make_standins; "
            "vals = {('PHONE', '010-1212-3434'), ('NAME', '최유나'), ('EMAIL', 'yuna.choi@corp.or.kr')}; "  # pii-ok
            "print(make_standins(vals, 'full', random.Random(9))[0])")
    outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                           env={**os.environ, "PYTHONHASHSEED": str(h)}).stdout for h in (1, 2, 3)}
    assert len(outs) == 1
