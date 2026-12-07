"""레포 안의 시크릿 · 개인정보 검사 (커밋 전 훅 · CI 용).

Teamproject_6 의 `scripts/check_boundaries.py` 에서 가져온 아이디어:
- 프록시와 같은 탐지기로 "애초에 레포에 비밀값이 들어가지 않게" 막는다 (마스킹은 2차 방어)
- 찾은 값은 앞 4글자만 출력한다 (CI 로그에 남지 않게)
- 일부러 넣은 가짜 값은 그 줄 끝에 `pii-ok` 를 적으면 통과

    secure-autofix scan                 # git 이 추적하는 파일 전부
    secure-autofix scan --staged        # 커밋 전: 스테이징된 파일만
    secure-autofix scan --exclude 'tests/*' --exclude 'examples/*'
"""

from __future__ import annotations

import fnmatch
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .masking import KeyValueSecretDetector, RegexDetector
from .masking.masker import resolve_overlaps

ALLOW_MARK = "pii-ok"
# 레포에 있으면 안 되는 것 (이름은 오탐이 많아 기본 검사에서 뺀다)
BLOCK_ENTITIES = {"PRIVATE_KEY", "AWS_ACCESS_KEY", "GITHUB_TOKEN", "API_KEY", "SLACK_TOKEN",
                  "GOOGLE_API_KEY", "JWT", "DB_URL", "BEARER", "URL_CREDENTIAL", "SECRET", "RRN", "CARD"}
WARN_ENTITIES = {"PHONE", "EMAIL"}
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".ico", ".woff", ".woff2", ".lock"}
EXAMPLE_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "users.noreply.github.com",
                         "noreply.anthropic.com")


@dataclass
class Finding:
    path: str
    line: int
    entity: str
    sample: str
    block: bool

    def __str__(self) -> str:
        level = "막음" if self.block else "경고"
        return f"[{level}] {self.path}:{self.line} {self.entity} ({self.sample[:4]}…)"


def _git_files(repo: Path, staged: bool) -> list[str]:
    args = ["git", "-C", str(repo), "diff", "--cached", "--name-only", "--diff-filter=ACM"] if staged \
        else ["git", "-C", str(repo), "ls-files"]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f]


def scan_text(path: str, text: str) -> list[Finding]:
    dets = [RegexDetector(), KeyValueSecretDetector()]
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if ALLOW_MARK in line:
            continue
        spans = resolve_overlaps(s for d in dets for s in d.detect(line))
        for s in spans:
            if s.entity == "EMAIL" and s.value.lower().endswith(EXAMPLE_EMAIL_DOMAINS):
                continue
            if s.entity in BLOCK_ENTITIES:
                findings.append(Finding(path, lineno, s.entity, s.value, True))
            elif s.entity in WARN_ENTITIES:
                findings.append(Finding(path, lineno, s.entity, s.value, False))
    return findings


def scan_repo(repo: Path, staged: bool = False, exclude: list[str] | None = None) -> list[Finding]:
    exclude = exclude or []
    findings: list[Finding] = []
    for rel in _git_files(repo, staged):
        if Path(rel).suffix.lower() in SKIP_SUFFIX or any(fnmatch.fnmatch(rel, g) for g in exclude):
            continue
        p = repo / rel
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        findings.extend(scan_text(rel, text))
    return findings
