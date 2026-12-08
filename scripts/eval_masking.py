"""마스킹 성능 평가: 엔티티별 Precision / Recall / F1 + 문장 단위 누출률 · 오탐률.

    python scripts/eval_masking.py                                   # dev, holdout 을 따로 리포트
    python scripts/eval_masking.py benchmarks/pii_holdout.jsonl --max-leak 0.4 --max-fp 0.2   # CI 임계값

데이터셋
- benchmarks/pii_dev.jsonl     : 규칙을 만들고 고칠 때 보는 데이터 (점수가 낙관적일 수밖에 없음)
- benchmarks/pii_holdout.jsonl : 규칙 수정에 쓰지 않는 데이터. 이 파일의 결과를 보고 규칙을 고치면 안 된다.
                                 실패 사례를 고치고 싶으면 그 샘플을 dev 로 옮기고, holdout 에는 새 샘플을 채운다.

정답 라벨과 (엔티티, 값) 쌍이 정확히 일치해야 TP 로 계산한다.
'누출률' = 정답 민감정보 중 하나라도 마스킹 후 텍스트에 그대로 남은 샘플 비율 (보안 관점의 핵심 지표).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from secure_autofix.masking import Masker, TokenVault, default_detectors

DEFAULT_SETS = ["benchmarks/pii_dev.jsonl", "benchmarks/pii_holdout.jsonl"]


@dataclass
class Score:
    name: str
    leaked: int
    n_pos: int
    false_alarm: int
    n_neg: int

    @property
    def leak_rate(self) -> float:
        return self.leaked / max(self.n_pos, 1)

    @property
    def fp_rate(self) -> float:
        return self.false_alarm / max(self.n_neg, 1)


def evaluate(path: str, masker: Masker, show_errors: bool = False) -> Score:
    tp, fp, fn = Counter(), Counter(), Counter()
    leaked = false_alarm = n_pos = n_neg = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ex = json.loads(line)
        gold = Counter((e, v) for e, v in ex["labels"])
        res = masker.mask(ex["text"], TokenVault())
        pred = Counter((s.entity, s.value) for s in res.spans)
        for k in gold | pred:
            hit = min(gold[k], pred[k])
            tp[k[0]] += hit
            fp[k[0]] += pred[k] - hit
            fn[k[0]] += gold[k] - hit
        if gold:
            n_pos += 1
            leaked += any(v in res.text for _, v in gold)
        else:
            n_neg += 1
            false_alarm += bool(pred)
        if show_errors and gold != pred:
            print(f"- {ex['text'][:70]!r}\n    gold={dict(gold)}\n    pred={dict(pred)}")

    print(f"\n### {path}")
    print(f"{'entity':<16}{'P':>7}{'R':>7}{'F1':>7}{'TP':>5}{'FP':>5}{'FN':>5}")
    for e in sorted(set(tp) | set(fp) | set(fn)) + ["ALL"]:
        t = sum(tp.values()) if e == "ALL" else tp[e]
        f_p = sum(fp.values()) if e == "ALL" else fp[e]
        f_n = sum(fn.values()) if e == "ALL" else fn[e]
        p = t / (t + f_p) if t + f_p else 1.0
        r = t / (t + f_n) if t + f_n else 1.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        print(f"{e:<16}{p:>7.2f}{r:>7.2f}{f1:>7.2f}{t:>5}{f_p:>5}{f_n:>5}")
    s = Score(path, leaked, n_pos, false_alarm, n_neg)
    print(f"누출률(민감정보 포함 샘플 중 원본이 남은 비율): {leaked}/{n_pos} = {s.leak_rate:.1%}")
    print(f"오탐률(민감정보 없는 샘플 중 무언가 마스킹된 비율): {false_alarm}/{n_neg} = {s.fp_rate:.1%}")
    return s


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("datasets", nargs="*", default=DEFAULT_SETS)
    ap.add_argument("--ner", action="store_true")
    ap.add_argument("--show-errors", action="store_true")
    ap.add_argument("--max-leak", type=float, default=None, help="이 누출률을 넘으면 종료 코드 1 (CI 용)")
    ap.add_argument("--max-fp", type=float, default=None, help="이 오탐률을 넘으면 종료 코드 1 (CI 용)")
    args = ap.parse_args()

    masker = Masker(default_detectors(use_ner=args.ner))
    failed = False
    for path in args.datasets:
        s = evaluate(path, masker, args.show_errors)
        if args.max_leak is not None and s.leak_rate > args.max_leak:
            print(f"❌ 누출률 {s.leak_rate:.1%} > 임계값 {args.max_leak:.1%}")
            failed = True
        if args.max_fp is not None and s.fp_rate > args.max_fp:
            print(f"❌ 오탐률 {s.fp_rate:.1%} > 임계값 {args.max_fp:.1%}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
