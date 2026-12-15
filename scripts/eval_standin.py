"""대역 검사 실험 A (탐지, LLM 안 씀). docs/prereg/2026-12-15-standin-check.md + 수정 문서.

    python scripts/eval_standin.py leak  --out eval_standin/leak     # P · H · N 케이스 × D0~D3
    python scripts/eval_standin.py limit --out eval_standin/limit    # L 케이스 × seed 1~20 × D1 · D2
    python scripts/eval_standin.py bugs  --out eval_standin/bugs     # 실제 버그셋 44개 × D0 · D1

결과: <out>/results.json, <out>/summary.md. 개인정보는 모두 가짜 예시이고, 결과 파일에는 판정만 남긴다(로그 원문 없음).
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import secrets
import shutil
import sys
import tempfile
import time
import urllib.parse
import zlib
from math import comb
from pathlib import Path

from secure_autofix.agent.collector import collect_context
from secure_autofix.agent.prompts import build_user_prompt
from secure_autofix.agent.repair_loop import scrub
from secure_autofix.agent.standin import StandinCheck, failing_ids, repo_values
from secure_autofix.agent.verify import instrument_command, parse_junit, split_canary
from secure_autofix.masking import Masker, TokenVault, default_detectors
from secure_autofix.sandbox import build_sandbox

ROOT = Path(__file__).resolve().parents[1]
LEAK = ROOT / "benchmarks/leak"
BUG_MANIFESTS = ["benchmarks/repair/kvalue_v1/manifest.json", "benchmarks/repair/kvalue_v2/manifest.json",
                 "benchmarks/repair/kvalue_v2b/manifest.json"]
DEMO = ROOT / "examples/kr_signup"
SEED = 20261215
CONDITIONS = {"D0": None, "D1": ("full", 3), "D2": ("full", 5), "D3": ("shape", 3)}
NUMERIC = {"PHONE", "RRN", "CARD", "BRN", "BANK_ACCOUNT"}


# ── 한 레포 실행 ────────────────────────────────────────────────────────────────

class Bench:
    def __init__(self, sandbox_kind: str, image: str, timeout: int):
        kw = {"timeout_s": timeout}
        if sandbox_kind != "local":
            kw["image"] = image
        self.sandbox = build_sandbox(sandbox_kind, **kw)
        self.masker = Masker(default_detectors())

    def prepare(self, src: Path, test_cmd: str) -> dict:
        """레포를 복사하고 기준 실행 · 프롬프트 마스킹(vault 채우기)까지 한다. RepairAgent 와 같은 순서."""
        work = Path(tempfile.mkdtemp(prefix="standin-eval-")) / "repo"
        shutil.copytree(src, work, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        command = instrument_command(test_cmd, test_timeout=10)
        canary = secrets.token_hex(6)
        res = self.sandbox.run(work, command, canary=canary)
        report, _ = split_canary(parse_junit(res.reports.get("junit.xml")), canary)
        output = scrub(res.output, canary)
        vault = TokenVault()
        self.masker.mask(build_user_prompt(collect_context(work, output), test_cmd), vault)
        return {"work": work, "command": command, "canary": canary, "report": report, "output": output,
                "exit": res.exit_code, "vault": vault, "seconds": res.duration_s}

    def runner(self, command: str, canary: str):
        def run(workdir: Path):
            r = self.sandbox.run(workdir, command, canary=canary)
            rep, _ = split_canary(parse_junit(r.reports.get("junit.xml")), canary)
            return scrub(r.output, canary), failing_ids(rep), r.exit_code
        return run

    def outbound(self, prep: dict, cond: str, seed: int) -> tuple[str, dict | None]:
        """조건별로 밖으로 나갈 실패 로그(마스킹 후)와 대역 검사 보고."""
        text, report = prep["output"], None
        if CONDITIONS[cond] is not None:
            level, k = CONDITIONS[cond]
            res = StandinCheck(rounds=k, level=level, seed=seed).check(
                prep["work"], prep["output"], failing_ids(prep["report"]), prep["exit"],
                self.runner(prep["command"], prep["canary"]), prep["vault"], self.masker,
                real_results=prep["report"].results if prep["report"] else None)
            text, report = res.text, res.report.to_dict()
        return self.masker.mask(text, prep["vault"]).text, report


def cleanup(prep: dict) -> None:
    shutil.rmtree(prep["work"].parent, ignore_errors=True)


def case_seed(case_id: str) -> int:
    return zlib.crc32(case_id.encode()) ^ SEED


# ── 판정 ───────────────────────────────────────────────────────────────────────

def leaked(outbound: str, secrets_: list[str]) -> bool:
    """정답 문자열의 min(6, 길이)글자 이상 조각이 남았는가."""
    for s in secrets_:
        n = min(6, len(s))
        if any(s[i:i + n] in outbound for i in range(len(s) - n + 1)):
            return True
    return False


def oracle_leaks(outbound: str, values: set[tuple[str, str]]) -> list[str]:
    """독립 판정기: 남은 누출의 엔티티 목록 (값은 돌려주지 않는다)."""
    found = []
    runs = ["".join(ch for ch in m.group() if ch.isdigit()) for m in re.finditer(r"[0-9][0-9 .\-/]*[0-9]", outbound)]
    for entity, value in values:
        if entity in NUMERIC:
            d = re.sub(r"\D", "", value)
            subs = {d[i:i + 6] for i in range(len(d) - 5)}
            if any(any(s in r for s in subs) for r in runs):
                found.append(entity)
        elif entity in ("NAME", "EMAIL"):
            forms = {value, value.lower(), value.upper(), json.dumps(value)[1:-1], urllib.parse.quote(value),
                     repr(value.encode())[2:-1], base64.b64encode(value.encode()).decode().rstrip("=")}
            forms |= {repr(f)[1:-1] for f in list(forms)}
            if any(len(f) >= 3 and f in outbound for f in forms):
                found.append(entity)
    return sorted(found)


def sign_test(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def binom_region(n: int, theta: float) -> tuple[int, int]:
    """이론값 theta 에서 양쪽 2.5% 를 뺀 정확 이항 구간 [lo, hi]."""
    pmf = [comb(n, x) * theta ** x * (1 - theta) ** (n - x) for x in range(n + 1)]
    lo, acc = 0, 0.0
    while lo < n and acc + pmf[lo] <= 0.025:
        acc += pmf[lo]
        lo += 1
    hi, acc = n, 0.0
    while hi > 0 and acc + pmf[hi] <= 0.025:
        acc += pmf[hi]
        hi -= 1
    return lo, hi


# ── 실험 ───────────────────────────────────────────────────────────────────────

def run_leak(bench: Bench, out: Path, suite: Path = LEAK) -> dict:
    manifest = json.loads((suite / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    for case in manifest["cases"]:
        if case["kind"] not in ("positive", "holdout", "negative"):
            continue
        prep = bench.prepare(suite / "cases" / case["path"], case["test_cmd"])
        try:
            for cond in CONDITIONS:
                text, report = bench.outbound(prep, cond, case_seed(case["id"]))
                row = {"case": case["id"], "kind": case["kind"], "cond": cond, "standin": report}
                if case["kind"] == "negative":
                    level = CONDITIONS[cond][0] if CONDITIONS[cond] else "full"
                    row["applies"] = level in case["levels"]
                    row["false_positive"] = row["applies"] and not all(k in text for k in case["keep"])
                else:
                    row["leak"] = leaked(text, case["secrets"])
                rows.append(row)
                print(f"{case['id']:<28} {cond}: " + (
                    f"leak={row['leak']}" if "leak" in row else f"fp={row['false_positive']}"), flush=True)
        finally:
            cleanup(prep)
    pos = [r for r in rows if r["kind"] in ("positive", "holdout")]
    summary = {}
    for cond in CONDITIONS:
        summary[cond] = {
            "leaks": sum(r["leak"] for r in pos if r["cond"] == cond),
            "leaks_holdout": sum(r["leak"] for r in pos if r["cond"] == cond and r["kind"] == "holdout"),
            "positives": sum(1 for r in pos if r["cond"] == cond),
            "false_positives": sum(r.get("false_positive", False) for r in rows if r["cond"] == cond),
            "fallbacks": sum(1 for r in rows if r["cond"] == cond and r["standin"]
                             and r["standin"]["verdict"] == "fallback"),
            "median_seconds": _median([r["standin"]["seconds"] for r in rows if r["cond"] == cond and r["standin"]]),
        }
    by_case = {}
    for r in pos:
        by_case.setdefault(r["case"], {})[r["cond"]] = r["leak"]
    wins = sum(1 for v in by_case.values() if v["D0"] and not v["D1"])
    losses = sum(1 for v in by_case.values() if v["D1"] and not v["D0"])
    summary["A-1"] = {"D1_better": wins, "D1_worse": losses, "p": round(sign_test(wins, losses), 6),
                      "confirmed": summary["D1"]["leaks"] < summary["D0"]["leaks"] and sign_test(wins, losses) < 0.05}
    summary["A-2"] = {"D1_false_positives": summary["D1"]["false_positives"],
                      "pass": summary["D1"]["false_positives"] == 0}
    return {"rows": rows, "summary": summary}


def run_limit(bench: Bench, out: Path, seeds: int, suite: Path = LEAK) -> dict:
    manifest = json.loads((suite / "manifest.json").read_text(encoding="utf-8"))
    rows, summary = [], {}
    for case in [c for c in manifest["cases"] if c["kind"] == "limit"]:
        prep = bench.prepare(suite / "cases" / case["path"], case["test_cmd"])
        try:
            for cond in ("D1", "D2"):
                caught = 0
                for seed in range(1, seeds + 1):
                    text, report = bench.outbound(prep, cond, seed)
                    hit = case["rendered"] not in text
                    caught += hit
                    rows.append({"case": case["id"], "cond": cond, "seed": seed, "caught": hit,
                                 "verdict": report["verdict"] if report else None})
                k = CONDITIONS[cond][1]
                theta = 1 - case["p_same"] ** k
                lo, hi = binom_region(seeds, theta)
                summary[f"{case['id']}/{cond}"] = {"caught": caught, "of": seeds, "theory": round(theta, 4),
                                                   "region": [lo, hi], "pass": lo <= caught <= hi}
                print(f"{case['id']:<14} {cond}: {caught}/{seeds} (이론 {theta:.3f}, 구간 {lo}~{hi})", flush=True)
        finally:
            cleanup(prep)
    summary["A-4"] = {"pass": all(v["pass"] for k, v in summary.items() if "/" in k)}
    return {"rows": rows, "summary": summary}


def run_bugs(bench: Bench, out: Path) -> dict:
    targets = []
    for m in BUG_MANIFESTS:
        mp = ROOT / m
        for bug in json.loads(mp.read_text(encoding="utf-8"))["bugs"]:
            targets.append((bug["id"], mp.parent / bug["path"], bug["test_cmd"]))
    targets.append(("examples/kr_signup", DEMO, "python -m pytest -p no:cacheprovider -q tests"))
    rows = []
    for bug_id, src, cmd in targets:
        prep = bench.prepare(src, cmd)
        try:
            values = set(prep["vault"].known_values()) | repo_values(prep["work"], bench.masker)
            row = {"bug": bug_id}
            for cond in ("D0", "D1"):
                text, report = bench.outbound(prep, cond, case_seed(bug_id))
                row[cond] = {"oracle_leaks": oracle_leaks(text, values), "standin": report,
                             "masked_chars": sum(len(m.group()) for m in re.finditer(r"\[(?:LOG_\d+|VARIES)\]", text))}
            rows.append(row)
            print(f"{bug_id:<40} D0={row['D0']['oracle_leaks']} D1={row['D1']['oracle_leaks']} "
                  f"{row['D1']['standin']['verdict'] if row['D1']['standin'] else '-'}", flush=True)
        finally:
            cleanup(prep)
    # 수정 문서(2026-12-15-amendment-standin-scope.md): kr_signup 은 개발에 써서 집계에서 빼고 따로 보고한다
    counted = [r for r in rows if r["bug"] != "examples/kr_signup"]
    d0 = sum(len(r["D0"]["oracle_leaks"]) for r in counted)
    d1 = sum(len(r["D1"]["oracle_leaks"]) for r in counted)
    known = {r["bug"]: r for r in counted if r["bug"].endswith(("phone_intl_prefix", "landline_seoul_area"))}
    fallbacks = sum(1 for r in counted if r["D1"]["standin"] and r["D1"]["standin"]["verdict"] == "fallback")
    summary = {
        "bugs": len(counted), "D0_leaks": d0, "D1_leaks": d1, "fallbacks": fallbacks,
        "fallback_share": round(fallbacks / max(len(counted), 1), 3),
        "known_cases": {k: {"D0": v["D0"]["oracle_leaks"], "D1": v["D1"]["oracle_leaks"]} for k, v in known.items()},
        "excluded_dev": {r["bug"]: {"D0": r["D0"]["oracle_leaks"], "D1": r["D1"]["oracle_leaks"],
                                    "verdict": r["D1"]["standin"]["verdict"] if r["D1"]["standin"] else None}
                         for r in rows if r["bug"] == "examples/kr_signup"},
        "median_seconds": _median([r["D1"]["standin"]["seconds"] for r in counted if r["D1"]["standin"]]),
    }
    summary["A-3"] = {
        "a_D1_le_D0": d1 <= d0,
        "b_known_removed (개발 중 확인, 독립 증거 아님)":
            all(v["D0"]["oracle_leaks"] and not v["D1"]["oracle_leaks"] for v in known.values()) and len(known) == 2,
        "c_fallback_le_25pct": summary["fallback_share"] <= 0.25,
    }
    summary["A-3"]["pass (a · c)"] = summary["A-3"]["a_D1_le_D0"] and summary["A-3"]["c_fallback_le_25pct"]
    return {"rows": rows, "summary": summary}


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    m = len(xs) // 2
    return round(xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2, 2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["leak", "limit", "bugs"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--sandbox", default="docker", choices=["docker", "local"])
    ap.add_argument("--image", default="secure-autofix-sandbox:py312")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--suite-dir", type=Path, default=LEAK, help="시험 세트 폴더 (개발용 예시로 바꿔 확인할 때)")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    bench = Bench(args.sandbox, args.image, args.timeout)
    t0 = time.perf_counter()
    if args.part == "leak":
        result = run_leak(bench, out, args.suite_dir)
    elif args.part == "limit":
        result = run_limit(bench, out, args.seeds, args.suite_dir)
    else:
        result = run_bugs(bench, out)
    result["summary"]["date"] = time.strftime("%Y-%m-%d")
    result["summary"]["seconds"] = round(time.perf_counter() - t0, 1)
    result["summary"]["sandbox"] = args.sandbox
    (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
