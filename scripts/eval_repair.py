"""복구 성능 평가: 버그마다 RepairAgent 를 k 번 실행해 pass@1 · pass@k · 시도 수 · 시간 · 토큰을 기록한다.

    python scripts/fetch_quixbugs.py                                    # 버그 데이터 준비 (최초 1회)
    LLM_API_KEY=... LLM_MODEL=gpt-4o-mini \\
    python scripts/eval_repair.py --manifest benchmarks/repair/quixbugs/manifest.json --k 3 --llm openai
    python scripts/eval_repair.py ... --mask-mode none                  # 마스킹 끈 대조군 (C0, 평가 전용)
    python scripts/eval_repair.py ... --mask-mode legend                # 토큰 + 범례 (C5)
    python scripts/eval_repair.py ... --inject-fake-pii                 # 코드 주석에 가짜 PII 삽입
    python scripts/eval_repair.py ... --llm oracle                      # 하네스 점검 (정답 패치, LLM 아님)

oracle 모드는 정답 코드와의 차이로 최소 패치를 만들어 같은 경로(마스킹 → 패치 적용 → 샌드박스 → 검증)를
통과시킨다. LLM 성능이 아니라 "평가 하네스가 정상인지" 를 보는 용도다. 결과를 LLM 성능으로 보고하지 말 것.

출력: <out>/results.json (실행별 원자료 + 요약), <out>/runs.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import tempfile
import time
import zlib
from math import comb
from pathlib import Path

from secure_autofix.agent import RepairAgent
from secure_autofix.agent.standin import StandinCheck
from secure_autofix.llm import ScriptedLLM, build_client
from secure_autofix.masking import Masker, default_detectors
from secure_autofix.proxy import SecureGateway
from secure_autofix.sandbox import build_sandbox

FAKE_PII_HEADER = (
    "# 담당자: 김민준 (minjun.kim@acme-shop.co.kr, 010-2345-6789)\n"  # pii-ok (평가용 가짜 값)
    "# 장애 문의 시 API 키 sk-proj-Xq9fK2mLp8RtZ4vN7bW1cY6dH3jE5gA0 로 재현 가능\n"  # pii-ok
)


def pass_at_k(n: int, c: int, k: int) -> float:
    """Chen et al. (2021) 의 비편향 추정량: n 번 중 c 번 성공일 때 k 번 안에 한 번 이상 성공할 확률."""
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def oracle_response(buggy: str, fixed: str, target: str) -> str:
    """파일 전체를 정답으로 바꾸는 SEARCH/REPLACE 블록 하나.
    (QuixBugs 정답 파일은 공백 · docstring 위치도 달라서 줄 단위 최소 diff 는 빈 SEARCH 를 만든다)"""
    return (f"## ANALYSIS\noracle patch\n\n### FILE: {target}\n"
            f"<<<<<<< SEARCH\n{buggy.rstrip(chr(10))}\n=======\n{fixed.rstrip(chr(10))}\n>>>>>>> REPLACE\n")


class MeteredGateway(SecureGateway):
    """복원 문제(모양이 바뀐 토큰 · 모르는 토큰) 수를 세고, 외부로 나간 그대로의 응답(토큰 상태)을 보관한다.
    모양이 바뀐 토큰은 분석 글(첫 '### FILE:' 앞)과 패치(그 뒤)로 나눠 센다. 패치 안이면 코드가 깨질 수 있다."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.leftover = self.unknown = self.leftover_patch = 0
        self.raw: list[str] = []

    def chat(self, *a, **kw):
        resp = super().chat(*a, **kw)
        self.leftover += resp.leftover_tokens
        self.unknown += len(resp.unknown_tokens)
        if resp.leftover_tokens:
            cut = resp.text.find("### FILE:")
            vault = kw.get("vault")
            if cut >= 0 and vault is not None:
                self.leftover_patch += Masker.leftover(resp.text[cut:], vault)
        self.raw.append(resp.raw_response)
        return resp


class Meter:
    """LLM 호출 래퍼: 호출 수 · 입출력 글자 수 · (가능하면) 토큰 수 집계."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = self.in_chars = self.out_chars = self.in_tokens = self.out_tokens = 0
        self.reasoning_tokens = 0
        self.providers: set[str] = set()

    def complete(self, messages, **kw):
        out = self.inner.complete(messages, **kw)
        self.calls += 1
        self.in_chars += sum(len(m["content"]) for m in messages)
        self.out_chars += len(out)
        usage = getattr(self.inner, "last_usage", None) or {}
        self.in_tokens += int(usage.get("prompt_tokens", 0))
        self.out_tokens += int(usage.get("completion_tokens", 0))
        self.reasoning_tokens += int(usage.get("reasoning_tokens", 0))
        if prov := getattr(self.inner, "last_provider", ""):
            self.providers.add(prov)
        return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--k", type=int, default=3, help="버그당 실행 횟수")
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--llm", default="openai", help="openai | anthropic | ollama | oracle")
    ap.add_argument("--llm-base-url", default=None)
    ap.add_argument("--sandbox", default="docker", choices=["docker", "local", "auto"])
    ap.add_argument("--image", default="secure-autofix-sandbox:py312")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--mask-mode", default="token", choices=["token", "none", "legend", "legend_shape", "token_note", "token_var"],
                    help="token: 토큰 마스킹(C2) · none: 마스킹 끔(C0, 평가 전용) · legend: 토큰+범례(C5) · "
                         "legend_shape: 토큰+구조만 범례(C6, 종류 · 브랜드 · 유효성 판정 없음)")
    ap.add_argument("--no-mask", action="store_true", help="--mask-mode none 과 같음 (이전 이름)")
    ap.add_argument("--inject-fake-pii", action="store_true", help="대상 파일 맨 위에 가짜 PII 주석 삽입")
    ap.add_argument("--only", default=None, help="쉼표로 구분한 버그 id 일부만")
    ap.add_argument("--standin", type=int, default=0, metavar="K",
                    help="대역 검사 K번 (0 = 끔). docs/prereg/2026-12-15-standin-check.md 실험 B")
    ap.add_argument("--standin-level", choices=["full", "shape"], default=None,
                    help="대역이 지킬 범례 수준 (기본: legend_shape 면 shape, 아니면 full)")
    ap.add_argument("--out", default="eval_out")
    args = ap.parse_args()

    manifest_path = Path(args.manifest)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    bugs = manifest["bugs"]
    if args.only:
        wanted = {b.strip() for b in args.only.split(",")}
        bugs = [b for b in bugs if b["id"] in wanted or b["path"] in wanted]

    if args.no_mask:
        args.mask_mode = "none"
    masker = Masker(detectors=[]) if args.mask_mode == "none" else Masker(default_detectors())
    sbx_kwargs = {"timeout_s": args.timeout}
    if args.sandbox != "local":
        sbx_kwargs["image"] = args.image
    sandbox = build_sandbox(args.sandbox, **sbx_kwargs)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    runs = []
    for bug in bugs:
        for i in range(args.k):
            work = Path(tempfile.mkdtemp()) / "repo"
            shutil.copytree(base / bug["path"], work)
            target = work / bug["target"]
            if args.inject_fake_pii:
                target.write_text(FAKE_PII_HEADER + target.read_text(encoding="utf-8"), encoding="utf-8")
            if args.llm == "oracle":
                fixed = (base / bug["oracle"]).read_text(encoding="utf-8")
                if args.inject_fake_pii:
                    fixed = FAKE_PII_HEADER + fixed
                inner = ScriptedLLM([oracle_response(target.read_text(encoding="utf-8"), fixed, bug["target"])])
            else:
                kw = {"base_url": args.llm_base_url} if args.llm_base_url else {}
                inner = build_client(args.llm, **kw)
            meter = Meter(inner)
            legend = {"legend": True, "legend_shape": "shape", "token_note": "note"}.get(args.mask_mode, False)
            gateway = MeteredGateway(meter, masker, legend=legend,
                                     token_style="var" if args.mask_mode == "token_var" else "token")
            standin = None
            if args.standin:
                # 버그 · 반복마다 고정된 seed (다시 돌려도 같은 대역)
                standin = StandinCheck(rounds=args.standin,
                                       level=args.standin_level or ("shape" if args.mask_mode == "legend_shape" else "full"),
                                       seed=zlib.crc32(f"{bug['id']}:{i}".encode()) ^ 20261215)
            agent = RepairAgent(gateway, sandbox, bug["test_cmd"], args.max_attempts, standin=standin)
            t0 = time.perf_counter()
            try:
                result = agent.run(work)
                status, err = result.status, ""
            except Exception as e:  # 평가는 계속 진행
                result, status, err = None, "error", f"{type(e).__name__}: {e}"
            dur = time.perf_counter() - t0
            attempts = result.attempts if result else []
            # 종료 코드는 0 인데 구조화 검증이 거부한 시도 = 예전 기준이었다면 '통과' 로 잘못 올라갔을 패치
            p0_rejections = sum(1 for a in attempts if a.sandbox and a.sandbox.exit_code == 0 and not a.passed)
            canary_hits = sum(1 for a in attempts if a.verdict and any("조작 감지" in r for r in a.verdict.reasons))
            risky_blocks = sum(1 for a in attempts if "조작할 수 있는 코드" in a.error)
            llm_errors = sum(1 for a in attempts if a.error.startswith("LLM 호출 실패"))
            error_samples = sorted({a.error for a in attempts if a.error.startswith("LLM 호출 실패")})
            # 시도별 기록: LLM 이 보낸 그대로(토큰 상태)의 응답 + 거부 사유. 원래 값으로 복원된 패치는 저장하지 않는다
            detail, j = [], 0
            for a in attempts:
                got = not a.error.startswith(("LLM 호출 실패", "보안 게이트웨이"))
                raw = gateway.raw[j] if got and j < len(gateway.raw) else ""
                j += got
                detail.append({
                    "attempt": a.number,
                    "llm_response_masked": raw[:6000],
                    "verdict": list(a.verdict.reasons) if a.verdict else [],
                    "error": a.error.split("\n", 1)[0][:300],
                })
            runs.append({
                "bug": bug["id"], "run": i, "status": status, "fixed": status == "fixed",
                "attempts": len(attempts), "seconds": round(dur, 2), "llm_calls": meter.calls,
                "in_chars": meter.in_chars, "out_chars": meter.out_chars,
                "in_tokens": meter.in_tokens, "out_tokens": meter.out_tokens,
                "reasoning_tokens": meter.reasoning_tokens, "providers": sorted(meter.providers),
                "verification": result.verification_mode if result else "",
                "p0_rejections": p0_rejections, "canary_detections": canary_hits,
                "risky_code_blocks": risky_blocks, "llm_errors": llm_errors, "llm_ok_calls": meter.calls,
                "llm_error_samples": error_samples, "error": err,
                "leftover_tokens": gateway.leftover, "leftover_in_patch": gateway.leftover_patch,
                "unknown_tokens": gateway.unknown, "attempts_detail": detail,
                "standin": result.standin if result else [],
            })
            shutil.rmtree(work.parent, ignore_errors=True)
            print(f"{bug['id']:<40} run {i}: {status:<16} attempts={len(attempts)} {dur:.1f}s", flush=True)

    per_bug = {}
    for r in runs:
        per_bug.setdefault(r["bug"], []).append(r["fixed"])
    n_bugs = max(len(per_bug), 1)
    summary = {
        "llm": args.llm, "model": str(getattr(inner, "model", "") or "") if bugs else "",
        "base_url": args.llm_base_url or "",
        "masking": "off" if args.mask_mode == "none" else "on", "mask_mode": args.mask_mode,
        "suite": manifest_path.parent.name, "fake_pii": args.inject_fake_pii,
        "k": args.k, "max_attempts": args.max_attempts, "bugs": len(per_bug), "runs": len(runs),
        "pass@1": round(sum(pass_at_k(len(v), sum(v), 1) for v in per_bug.values()) / n_bugs, 4),
        f"pass@{args.k}": round(sum(pass_at_k(len(v), sum(v), args.k) for v in per_bug.values()) / n_bugs, 4),
        "avg_attempts_when_fixed": round(sum(r["attempts"] for r in runs if r["fixed"]) /
                                         max(sum(r["fixed"] for r in runs), 1), 2),
        "avg_seconds": round(sum(r["seconds"] for r in runs) / max(len(runs), 1), 2),
        "total_in_tokens": sum(r["in_tokens"] for r in runs),
        "total_out_tokens": sum(r["out_tokens"] for r in runs),
        "total_reasoning_tokens": sum(r["reasoning_tokens"] for r in runs),
        "providers": sorted({p for r in runs for p in r["providers"]}),
        "extra_body": os.getenv("LLM_EXTRA_BODY", ""),
        "p0_rejections": sum(r["p0_rejections"] for r in runs),
        "canary_detections": sum(r["canary_detections"] for r in runs),
        "risky_code_blocks": sum(r["risky_code_blocks"] for r in runs),
        "llm_errors": sum(r["llm_errors"] for r in runs),
        "llm_ok_calls": sum(r["llm_ok_calls"] for r in runs),
        "llm_error_samples": sorted({m for r in runs for m in r["llm_error_samples"]})[:5],
        "run_errors": sum(r["status"] == "error" for r in runs),
        "leftover_tokens": sum(r["leftover_tokens"] for r in runs),
        "leftover_in_patch": sum(r["leftover_in_patch"] for r in runs),
        "unknown_tokens": sum(r["unknown_tokens"] for r in runs),
        "structured_verification_runs": sum(r["verification"] == "structured" for r in runs),
        "standin_k": args.standin,
        "standin_checks": sum(len(r["standin"]) for r in runs),
        "standin_fallbacks": sum(c["verdict"] == "fallback" for r in runs for c in r["standin"]),
        "standin_derived_spans": sum(c["derived_spans"] for r in runs for c in r["standin"]),
        "standin_seconds": round(sum(c["seconds"] for r in runs for c in r["standin"]), 1),
        "date": time.strftime("%Y-%m-%d"),
    }
    (out_dir / "results.json").write_text(json.dumps({"summary": summary, "runs": runs}, ensure_ascii=False,
                                                     indent=2), encoding="utf-8")
    with (out_dir / "runs.csv").open("w", newline="", encoding="utf-8") as f:
        fields = [k for k in runs[0] if k != "attempts_detail"] if runs else ["bug"]
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(runs)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.llm != "oracle" and runs and summary["llm_ok_calls"] == 0:
        # LLM 이 한 번도 응답하지 않았으면 성능 숫자가 아니다 → 실패로 끝내서 눈에 띄게
        print("❌ LLM 호출이 한 번도 성공하지 않았습니다. 성능 결과로 쓰면 안 됩니다.", file=sys.stderr)
        for m in summary["llm_error_samples"]:
            print(f"   {m}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
