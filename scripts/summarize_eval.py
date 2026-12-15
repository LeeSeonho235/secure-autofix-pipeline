"""eval_repair.py 결과(results.json 여러 개)를 docs/evaluation.md 표 형식의 마크다운으로 묶는다.

    python scripts/summarize_eval.py eval_out/*/results.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MODE_LABEL = {"none": "C0 마스킹 없음", "token": "C2 토큰", "legend": "C5 토큰+범례",
              "legend_shape": "C6 토큰+구조만 범례", "token_note": "C2n 토큰+교정 문구",
              "token_var": "C2v 변수형 토큰"}


def condition(s: dict) -> str:
    if str(s.get("suite", "")).startswith("kvalue"):
        label = MODE_LABEL.get(s.get("mask_mode", "token"), s.get("mask_mode"))
        if s.get("standin_k"):
            label += f" + 대역 검사(k={s['standin_k']}, 대체 {s.get('standin_fallbacks', 0)}/{s.get('standin_checks', 0)})"
        return f"{s['suite']} · {label}"
    if s.get("fake_pii") and s.get("mask_mode") == "legend":
        return "가짜 PII + " + MODE_LABEL["legend"]
    if not s.get("fake_pii"):
        return "기본 (마스킹 ON)"
    return "가짜 PII + 마스킹 " + ("ON" if s.get("masking") == "on" else "OFF")


def main(paths: list[str]) -> int:
    rows, problems = [], []
    for p in paths:
        s = json.loads(Path(p).read_text(encoding="utf-8"))["summary"]
        if s.get("llm_errors") or s.get("run_errors"):
            ok = s.get("llm_ok_calls", "?")
            problems.append(f"- {condition(s)}: LLM 성공 호출 {ok}회, 실패 {s.get('llm_errors', 0)}회"
                            + "".join(f"\n  - `{m}`" for m in s.get("llm_error_samples", [])))
        k = s["k"]
        rows.append(
            f"| {s['date']} | {s['model']} | {condition(s)} | {s['bugs']} | {k} | {s['pass@1']:.3f} | "
            f"{s.get(f'pass@{k}', 0):.3f} | {s['avg_attempts_when_fixed']} | {s['avg_seconds']}s | "
            f"{s['total_in_tokens']:,} / {s['total_out_tokens']:,} | (토큰 × 단가) | {s['p0_rejections']} | "
            f"{s.get('canary_detections', 0)} | {s.get('risky_code_blocks', 0)} | "
            f"{s['structured_verification_runs']}/{s['runs']} | {s.get('llm_errors', 0)} | "
            f"{s.get('leftover_tokens', 0)} ({s.get('leftover_in_patch', 0)}) / {s.get('unknown_tokens', 0)} | "
            f"{s.get('total_reasoning_tokens', 0):,} | {', '.join(s.get('providers', [])) or '-'} |")
    if problems:
        print("> [!WARNING]\n> **LLM 호출 오류가 있습니다.** 오류가 난 조건의 숫자는 모델 성능이 아닙니다.\n")
        print("\n".join(problems) + "\n")
    print("| 날짜 | 모델 | 조건 | 버그 | k | pass@1 | pass@k | 평균 시도 | 평균 시간 | 입력/출력 토큰 | 비용 | "
          "p0_rejections | 카나리 감지 | 위험 코드 차단 | 구조화 검증 | LLM 오류 | 복원 실패: 모양 변형 (그중 패치 안) / 모르는 토큰 | 추론 토큰 | 제공사 |")
    print("|" + "---|" * 19)
    print("\n".join(sorted(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
