"""마스킹 성능 평가: 엔티티별 Precision / Recall / F1 + 문장 단위 누출률.

    python scripts/eval_masking.py benchmarks/pii_samples.jsonl [--ner]

정답 라벨과 (엔티티, 값) 쌍이 정확히 일치해야 TP 로 계산한다.
'누출률' = 정답 민감정보 중 하나라도 마스킹 후 텍스트에 그대로 남은 샘플 비율 (보안 관점의 핵심 지표).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from secure_autofix.masking import Masker, TokenVault, default_detectors


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", nargs="?", default="benchmarks/pii_samples.jsonl")
    ap.add_argument("--ner", action="store_true")
    ap.add_argument("--show-errors", action="store_true")
    args = ap.parse_args()

    masker = Masker(default_detectors(use_ner=args.ner))
    tp, fp, fn = Counter(), Counter(), Counter()
    leaked = false_alarm = n_pos = n_neg = 0

    for line in Path(args.dataset).read_text(encoding="utf-8").splitlines():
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
        if args.show_errors and gold != pred:
            print(f"- {ex['text'][:70]!r}\n    gold={dict(gold)}\n    pred={dict(pred)}")

    ents = sorted(set(tp) | set(fp) | set(fn))
    print(f"{'entity':<16}{'P':>7}{'R':>7}{'F1':>7}{'TP':>5}{'FP':>5}{'FN':>5}")
    for e in ents + ["ALL"]:
        t = sum(tp.values()) if e == "ALL" else tp[e]
        f_p = sum(fp.values()) if e == "ALL" else fp[e]
        f_n = sum(fn.values()) if e == "ALL" else fn[e]
        p = t / (t + f_p) if t + f_p else 1.0
        r = t / (t + f_n) if t + f_n else 1.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        print(f"{e:<16}{p:>7.2f}{r:>7.2f}{f1:>7.2f}{t:>5}{f_p:>5}{f_n:>5}")
    print(f"\n누출률(민감정보 포함 샘플 중 원본이 남은 비율): {leaked}/{n_pos} = {leaked / max(n_pos, 1):.1%}")
    print(f"오탐률(민감정보 없는 샘플 중 무언가 마스킹된 비율): {false_alarm}/{n_neg} = {false_alarm / max(n_neg, 1):.1%}")


if __name__ == "__main__":
    main()
