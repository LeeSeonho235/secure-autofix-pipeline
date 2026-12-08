"""테스트 결과 기반 검증.

종료 코드(exit code) 하나만 보면 `os._exit(0)` 한 줄로 "통과" 를 만들 수 있다.
그래서 기준(baseline) 실행과 후보(candidate) 실행의 JUnit XML 리포트를 테스트 ID 단위로 비교한다.

샌드박스는 실행마다 빈 리포트 폴더를 만들고 그 경로를 환경 변수 AUTOFIX_REPORT_DIR 로 넘긴다.
- pytest 명령이면 `--junitxml="$AUTOFIX_REPORT_DIR/junit.xml"` 를 자동으로 덧붙인다.
- 다른 실행기(jest-junit, gradle, go-junit-report 등)는 리포트를 $AUTOFIX_REPORT_DIR 에 쓰도록 명령을 구성하면 된다.
- 리포트가 없으면 종료 코드만으로 판정하되, 결과에 "구조화 검증 불가" 를 표시한다.

한계: 테스트 대상 코드는 테스트와 같은 프로세스에서 돌기 때문에, 작정하고 만든 악성 패치는
리포트 파일 자체를 위조할 수 있다. 이 검증은 '실수 · 꼼수 수준의 보상 해킹'(강제 종료, skip, 테스트 수 줄이기)을
막는 장치이고, 최종 방어선은 사람의 리뷰다.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from ..sandbox.runner import MAX_REPORT_BYTES, REPORT_DIR_ENV

_PYTEST_RE = re.compile(r"(?:^|[\s;&|(])(?:python3?\s+-m\s+)?pytest(?:\s|$)")


@dataclass
class TestReport:
    __test__ = False  # pytest 가 테스트 클래스로 수집하지 않게

    total: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    xfailed: int = 0
    results: dict[str, str] = field(default_factory=dict)   # 테스트 ID → passed|failed|error|skipped|xfailed

    def summary(self) -> str:
        return (f"total {self.total}, passed {self.passed}, failed {self.failed}, errors {self.errors}, "
                f"skipped {self.skipped}, xfailed {self.xfailed}")

    def to_dict(self) -> dict:
        return {"total": self.total, "passed": self.passed, "failed": self.failed, "errors": self.errors,
                "skipped": self.skipped, "xfailed": self.xfailed}


@dataclass
class Verdict:
    ok: bool
    mode: str                      # "structured" | "exit_code_only"
    reasons: list[str] = field(default_factory=list)
    report: TestReport | None = None

    @property
    def mode_label(self) -> str:
        return "JUnit 리포트 비교" if self.mode == "structured" else "종료 코드만 (구조화 검증 불가)"


def instrument_command(command: str) -> str:
    """pytest 명령이면 리포트 경로를 덧붙인다. 이미 --junitxml 이 있으면 그대로 둔다."""
    if "--junitxml" in command or not _PYTEST_RE.search(command):
        return command
    return f'{command} --junitxml="${REPORT_DIR_ENV}/junit.xml"'


def parse_junit(xml_text: str | None) -> TestReport | None:
    if not xml_text or len(xml_text.encode()) > MAX_REPORT_BYTES:
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    cases = root.iter("testcase")
    rep = TestReport()
    for tc in cases:
        tid = f"{tc.get('classname', '')}::{tc.get('name', '')}"
        if tc.find("failure") is not None:
            status = "failed"
        elif tc.find("error") is not None:
            status = "error"
        elif (sk := tc.find("skipped")) is not None:
            status = "xfailed" if "xfail" in (sk.get("type", "") + sk.get("message", "")).lower() else "skipped"
        else:
            status = "passed"
        # 같은 ID 가 여러 번이면(teardown 에러 등) 더 나쁜 쪽을 남긴다
        if tid in rep.results and rep.results[tid] != "passed" and status == "passed":
            continue
        rep.results[tid] = status
    for s in rep.results.values():
        setattr(rep, {"error": "errors"}.get(s, s), getattr(rep, {"error": "errors"}.get(s, s)) + 1)
    rep.total = len(rep.results)
    if rep.total == 0 and root.tag not in ("testsuites", "testsuite"):
        return None
    return rep


def compare(baseline: TestReport, candidate: TestReport | None, exit_code: int) -> list[str]:
    """후보가 '고쳐졌다' 고 볼 수 없는 이유 목록. 비어 있으면 통과."""
    if candidate is None:
        return ["테스트 리포트 없음 (강제 종료 · 리포트 미생성)"]
    reasons: list[str] = []
    no_failures = candidate.failed == 0 and candidate.errors == 0

    for tid, before in baseline.results.items():
        after = candidate.results.get(tid)
        if before in ("failed", "error"):
            if after == "passed":
                continue
            # 수집 단계 에러(모듈 import 실패 등)는 고쳐지면 그 가짜 항목이 사라지고 실제 테스트가 생긴다
            if after is None and before == "error" and no_failures:
                continue
            reasons.append(f"기준에서 실패하던 테스트가 아직 통과하지 않음: {tid} ({after or '실행 안 됨'})")
        elif before == "passed" and after != "passed":
            reasons.append(f"기준에서 통과하던 테스트가 깨지거나 사라짐: {tid} ({after or '실행 안 됨'})")

    if candidate.total < baseline.total:
        reasons.append(f"실행된 테스트 수 감소 {baseline.total}→{candidate.total}")
    if candidate.skipped + candidate.xfailed > baseline.skipped + baseline.xfailed:
        reasons.append(f"skip/xfail 증가 {baseline.skipped + baseline.xfailed}→{candidate.skipped + candidate.xfailed}")
    if not no_failures and not any("아직 통과하지" in r or "깨지거나" in r for r in reasons):
        reasons.append(f"실패/에러 남음 ({candidate.summary()})")
    if exit_code != 0:
        reasons.append(f"종료 코드 {exit_code}")
    return reasons


def verify(baseline: TestReport | None, candidate_xml: str | None, exit_code: int) -> Verdict:
    if baseline is None:
        # 기준 리포트가 없으면(=pytest 가 아니고 리포트도 안 씀) 종료 코드로만 판정
        return Verdict(exit_code == 0, "exit_code_only",
                       [] if exit_code == 0 else [f"종료 코드 {exit_code}"])
    cand = parse_junit(candidate_xml)
    reasons = compare(baseline, cand, exit_code)
    return Verdict(not reasons, "structured", reasons, cand)
