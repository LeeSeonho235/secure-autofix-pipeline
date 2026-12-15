"""명령행 도구.

  secure-autofix proxy  --port 8080                       # 보안 프록시 서버
  secure-autofix mask   FILE                              # 마스킹 결과 미리보기
  secure-autofix repair --repo . --test-cmd "pytest -q"   # 복구 파이프라인 (CI 에서 실행)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from .agent import PatchPolicy, RepairAgent
from .llm import build_client
from .masking import KnownNamesDetector, Masker, TokenVault, default_detectors
from .proxy.gateway import SecureGateway
from .sandbox import build_sandbox


def _known_names(args) -> list[str]:
    names: list[str] = []
    if getattr(args, "names_file", None):
        names += KnownNamesDetector.from_file(args.names_file).names
    if getattr(args, "names_from_git", False):
        names += KnownNamesDetector.from_git(getattr(args, "repo", ".")).names
    return names


def _masker(args) -> Masker:
    allow = [a.strip() for a in (args.allowlist or "").split(",") if a.strip()]
    return Masker(default_detectors(use_ner=args.ner, ner_model=args.ner_model,
                                    known_names=_known_names(args)), allowlist=allow)


def cmd_proxy(args) -> int:
    import uvicorn

    from .proxy.app import create_app
    llm = build_client(args.llm, **({"responses_file": args.mock_responses} if args.mock_responses else {}))
    uvicorn.run(create_app(llm=llm, masker=_masker(args), audit_log=args.audit_log,
                           legend=True if args.legend else None),
                host=args.host, port=args.port)
    return 0


def cmd_mask(args) -> int:
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    res = _masker(args).mask(text, TokenVault())
    print(res.text)
    print(json.dumps(res.counts, ensure_ascii=False), file=sys.stderr)
    return 0


class OutboundRecorder:
    """외부 LLM 으로 실제로 나간 메시지(마스킹 후)와 받은 응답(복원 전)을 JSONL 로 남긴다.
    게이트웨이 안쪽(마스킹 뒤)에 끼우므로 원래 값은 기록되지 않는다. 데모 · 감사용."""

    def __init__(self, inner, path: str):
        self.inner = inner
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.model = getattr(inner, "model", "")

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def complete(self, messages, **kw):
        out = self.inner.complete(messages, **kw)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"messages": messages, "response": out}, ensure_ascii=False) + "\n")
        return out


def cmd_repair(args) -> int:
    repo = Path(args.repo).resolve()
    llm_kwargs = {"responses_file": args.mock_responses} if args.llm in ("mock", "scripted") else {}
    if args.llm_base_url:
        llm_kwargs["base_url"] = args.llm_base_url
    llm = build_client(args.llm, **llm_kwargs)
    if args.save_outbound:
        llm = OutboundRecorder(llm, args.save_outbound)
    gateway = SecureGateway(llm, _masker(args), audit_log=args.audit_log, legend=args.legend)

    sbx_kwargs = {"timeout_s": args.timeout}
    if args.sandbox in ("docker", "auto"):
        sbx_kwargs.update(image=args.image, memory=args.memory, cpus=args.cpus, runtime=args.runtime,
                          seccomp_profile=args.seccomp_profile, ulimit_nofile=args.ulimit_nofile,
                          ulimit_fsize=args.ulimit_fsize)
    sandbox = build_sandbox(args.sandbox, **sbx_kwargs)

    failure_log = Path(args.failure_log).read_text(encoding="utf-8") if args.failure_log else None
    standin = None
    if args.standin_check:
        from .agent.standin import StandinCheck
        # 범례를 끈 경우에도 모양 수준으로 검사한다 (그때는 모양 정보가 공개 범위로 취급된다)
        standin = StandinCheck(rounds=args.standin_check,
                               level=args.standin_level or ("full" if args.legend else "shape"))
    agent = RepairAgent(gateway, sandbox, args.test_cmd, args.max_attempts, test_timeout=args.test_timeout,
                        policy=PatchPolicy(allow_test_edits=args.allow_test_edits, allow_new_files=args.allow_new_files,
                                    risky_code="warn" if args.allow_risky_code else "block"),
                        standin=standin)
    result = agent.run(repo, failure_log)

    print(f"\n=== 결과: {result.status} (시도 {len(result.attempts)}회) ===")
    mode = "JUnit 리포트 비교" if result.verification_mode == "structured" else "종료 코드만 (구조화 검증 불가)"
    print(f"검증 방식: {mode}")
    for a in result.attempts:
        why = f"  사유={'; '.join(a.verdict.reasons)}" if a.verdict and a.verdict.reasons else ""
        print(f"  #{a.number}: {'PASS' if a.passed else 'FAIL'}  마스킹={a.masked_entities}{why}")
    if result.diff:
        print("\n--- 검증된 패치 ---\n" + result.diff)

    if args.output:
        # 결과 파일은 CI 아티팩트로 올라가 다른 사람이 받을 수 있으므로 PR 본문처럼 다시 가린다
        redactor = _masker(args)

        def red(text: str) -> str:
            return redactor.mask(text, TokenVault()).text

        Path(args.output).write_text(json.dumps({
            "status": result.status, "session": result.session_id,
            "verification": {
                "mode": result.verification_mode,
                "note": "" if result.verification_mode == "structured" else "구조화 검증 불가 (종료 코드만 사용)",
                "baseline": result.baseline_report.to_dict() if result.baseline_report else None,
            },
            "attempts": [{"n": a.number, "passed": a.passed, "analysis": red(a.analysis),
                          "verify_reasons": [red(r) for r in (a.verdict.reasons if a.verdict else [])],
                          "report": a.verdict.report.to_dict() if a.verdict and a.verdict.report else None,
                          "error": red(a.error[-2000:]), "masked": a.masked_entities} for a in result.attempts],
            "diff": red(result.diff),
            "standin": result.standin,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    ci_url = None
    if os.getenv("GITHUB_RUN_ID"):
        ci_url = f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/{os.getenv('GITHUB_REPOSITORY')}/actions/runs/{os.getenv('GITHUB_RUN_ID')}"
    if result.fixed and args.pr_bundle:
        from .pr import build_bundle
        build_bundle(result, args.test_cmd, _masker(args), ci_url).save(args.pr_bundle)
        print(f"\nPR 번들 저장: {args.pr_bundle}  (PR 은 'secure-autofix create-pr --bundle' 단계에서 생성)")
    if result.fixed and (args.create_pr or args.dry_run_pr):
        from .pr import GitHubPRCreator
        pr = GitHubPRCreator(repo, base_branch=args.base_branch, masker=_masker(args)).create(
            result, args.test_cmd, dry_run=args.dry_run_pr, ci_run_url=ci_url)
        if args.dry_run_pr:
            out = Path(args.pr_body_out or "autofix_pr_body.md")
            out.write_text(pr.body, encoding="utf-8")
            print(f"\n[dry-run] PR 본문 저장: {out}  (브랜치 예정: {pr.branch})")
        else:
            print(f"\nPR 생성: {pr.url}")
    return 0 if result.status in ("fixed", "already_passing") else 1


def cmd_create_pr(args) -> int:
    from .pr import GitHubPRCreator, PRBundle
    bundle_dir = Path(args.bundle)
    if not (bundle_dir / "bundle.json").is_file():
        print("PR 번들이 없습니다 (복구 실패 또는 이미 통과). PR 을 만들지 않습니다.")
        return 0
    pr = GitHubPRCreator(Path(args.repo).resolve(), base_branch=args.base_branch).open(PRBundle.load(bundle_dir))
    print(f"PR 생성: {pr.url}")
    return 0


def cmd_scan(args) -> int:
    from .scan import scan_repo
    findings = scan_repo(Path(args.repo).resolve(), staged=args.staged, exclude=args.exclude)
    for f in findings:
        print(f)
    blocked = [f for f in findings if f.block]
    print(f"\n막음 {len(blocked)}건, 경고 {len(findings) - len(blocked)}건"
          + ("  (가짜 값이면 줄 끝에 pii-ok 를 적으세요)" if blocked else ""))
    return 1 if blocked else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="secure-autofix")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def masking_opts(p):
        p.add_argument("--ner", action="store_true", help="NER 모델 탐지 사용 (pip install .[ner])")
        p.add_argument("--ner-model", default=None)
        p.add_argument("--allowlist", default="", help="마스킹하지 않을 값 (쉼표 구분)")
        p.add_argument("--names-file", default=None, help="항상 가릴 이름 목록 파일 (한 줄에 하나)")
        p.add_argument("--names-from-git", action="store_true", help="git 커밋 작성자 이름도 가림")
        p.add_argument("--audit-log", default=None, help="감사 로그 JSONL 경로")

    p = sub.add_parser("proxy", help="OpenAI 호환 보안 프록시 실행")
    p.add_argument("--host", default="127.0.0.1", help="외부에 열려면 0.0.0.0 (PROXY_API_KEYS 필수)")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--llm", default=os.getenv("LLM_PROVIDER", "openai"))
    p.add_argument("--mock-responses", default=None)
    p.add_argument("--legend", action="store_true",
                   help="토큰 범례(개인정보가 아닌 구조 정보)를 붙임. 환경변수 PROXY_LEGEND=1 과 같음")
    masking_opts(p)
    p.set_defaults(func=cmd_proxy)

    p = sub.add_parser("mask", help="파일 마스킹 미리보기")
    p.add_argument("file")
    masking_opts(p)
    p.set_defaults(func=cmd_mask)

    p = sub.add_parser("create-pr", help="저장된 PR 번들로 브랜치 · 커밋 · PR 생성 (GITHUB_TOKEN 필요)")
    p.add_argument("--bundle", required=True)
    p.add_argument("--repo", default=".")
    p.add_argument("--base-branch", default=None)
    p.set_defaults(func=cmd_create_pr)

    p = sub.add_parser("scan", help="레포의 시크릿 · 개인정보 검사 (커밋 전 훅 · CI)")
    p.add_argument("--repo", default=".")
    p.add_argument("--staged", action="store_true", help="스테이징된 파일만")
    p.add_argument("--exclude", action="append", default=[], help="제외할 경로 glob (여러 번 지정 가능)")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("repair", help="실패한 테스트 자동 복구")
    p.add_argument("--repo", default=".")
    p.add_argument("--test-cmd", required=True)
    p.add_argument("--failure-log", default=None, help="CI 실패 로그 파일 (없으면 샌드박스에서 직접 재현)")
    p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--save-outbound", default=None,
                   help="외부 LLM 으로 나간 메시지(마스킹 후)와 응답을 JSONL 로 저장 (데모 · 감사용)")
    p.add_argument("--legend", action=argparse.BooleanOptionalAction, default=True,
                   help="토큰 범례(형식 · 유효성 같은 구조 정보)를 프롬프트 맨 위에 붙임 (기본 켬, docs/evaluation.md 3장)")
    p.add_argument("--standin-check", type=int, default=0, metavar="K",
                   help="대역 검사: 실패 로그를 대역 값으로 K번 다시 돌려 진짜 값에 따라 바뀌는 구간을 가림 "
                        "(0 = 끔, 기본 끔. docs/prereg/2026-12-15-standin-check.md)")
    p.add_argument("--standin-level", choices=["full", "shape"], default=None,
                   help="대역이 지킬 범례 수준 (기본: --legend 면 full, 아니면 shape)")
    p.add_argument("--llm", default=os.getenv("LLM_PROVIDER", "openai"),
                   choices=["openai", "openai-compatible", "vllm", "ollama", "anthropic", "mock"])
    p.add_argument("--llm-base-url", default=None, help="예: 사내 보안 프록시 http://proxy:8080/v1")
    p.add_argument("--mock-responses", default=None)
    p.add_argument("--sandbox", default="docker", choices=["docker", "local", "auto"])
    p.add_argument("--image", default="secure-autofix-sandbox:py312")
    p.add_argument("--memory", default="512m")
    p.add_argument("--cpus", default="1.0")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--test-timeout", type=int, default=None,
                   help="테스트 하나당 시간 제한(초, pytest-timeout). 기본: --timeout 의 1/10 (2~30초)")
    p.add_argument("--runtime", default=None, help="Docker 런타임 (예: runsc = gVisor)")
    p.add_argument("--seccomp-profile", default=None, help="seccomp 프로필 JSON 경로")
    p.add_argument("--ulimit-nofile", type=int, default=1024)
    p.add_argument("--ulimit-fsize", type=int, default=None, help="파일 크기 상한 (블록 수)")
    p.add_argument("--allow-test-edits", action="store_true")
    p.add_argument("--allow-new-files", action="store_true", help="패치가 새 파일을 만드는 것을 허용 (보호 목록은 그대로)")
    p.add_argument("--allow-risky-code", action="store_true",
                   help="테스트 조작 의심 코드(pytest · sys.exit · atexit 등)를 거부하지 않고 경고만 (PR 은 draft)")
    p.add_argument("--create-pr", action="store_true")
    p.add_argument("--dry-run-pr", action="store_true", help="PR 을 만들지 않고 본문만 파일로 저장")
    p.add_argument("--pr-body-out", default=None)
    p.add_argument("--pr-bundle", default=None,
                   help="PR 을 직접 만들지 않고 번들 폴더로 저장 (토큰 없는 단계에서 사용)")
    p.add_argument("--base-branch", default=None)
    p.add_argument("--output", default=None, help="결과 JSON 저장 경로")
    masking_opts(p)
    p.set_defaults(func=cmd_repair)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
