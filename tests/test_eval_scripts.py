"""P7: 평가 스크립트 (pass@k 계산, oracle 하네스 점검, 마스킹 ON/OFF)."""

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import eval_repair  # noqa: E402


@pytest.mark.parametrize(("n", "c", "k", "expected"), [
    (3, 0, 1, 0.0), (3, 3, 1, 1.0), (3, 1, 1, 1 / 3), (3, 1, 3, 1.0), (5, 2, 2, 0.7), (10, 0, 5, 0.0),
])
def test_pass_at_k(n, c, k, expected):
    assert eval_repair.pass_at_k(n, c, k) == pytest.approx(expected)


def _manifest(tmp_path):
    """buggy_shop 을 버그 1개짜리 벤치마크로 만든다 (정답 = mock_responses 2번째 패치 적용본)."""
    base = tmp_path / "bench"
    shutil.copytree(ROOT / "examples/buggy_shop", base / "shop")
    (base / "_oracle").mkdir()
    src = (base / "shop/shop/discount.py").read_text(encoding="utf-8")
    fixed = (src.replace("round(price * percent / 100)", "round(price * (100 - percent) / 100)")
                .replace("total > COUPON_THRESHOLD", "total >= COUPON_THRESHOLD"))
    (base / "_oracle/discount.py").write_text(fixed, encoding="utf-8")
    (base / "manifest.json").write_text(json.dumps({"bugs": [{
        "id": "demo/shop", "path": "shop", "target": "shop/discount.py", "oracle": "_oracle/discount.py",
        "test_cmd": "python -m pytest -p no:cacheprovider"}]}), encoding="utf-8")
    return base / "manifest.json"


@pytest.mark.parametrize("extra", [[], ["--inject-fake-pii"], ["--inject-fake-pii", "--no-mask"]])
def test_eval_oracle_harness(tmp_path, monkeypatch, extra):
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["eval_repair.py", "--manifest", str(_manifest(tmp_path)), "--k", "2",
                                      "--llm", "oracle", "--sandbox", "local", "--out", str(out), *extra])
    assert eval_repair.main() == 0
    data = json.loads((out / "results.json").read_text(encoding="utf-8"))
    s = data["summary"]
    assert s["pass@1"] == 1.0 and s["pass@2"] == 1.0 and s["runs"] == 2
    assert s["masking"] == ("off" if "--no-mask" in extra else "on")
    assert s["structured_verification_runs"] == 2
    assert (out / "runs.csv").read_text(encoding="utf-8").startswith("bug,run,status")


def test_no_mask_really_sends_raw_values(tmp_path):
    """대조군이 정말로 마스킹을 끄는지 (끄지 않으면 ON/OFF 비교가 무의미)."""
    from secure_autofix.llm import ScriptedLLM
    from secure_autofix.masking import Masker
    from secure_autofix.proxy import SecureGateway
    llm = ScriptedLLM(["x"])
    SecureGateway(llm, Masker(detectors=[])).chat([{"role": "user", "content": eval_repair.FAKE_PII_HEADER}])
    assert "minjun.kim@acme-shop.co.kr" in llm.all_outbound_text()


def test_summarize_eval_table(tmp_path, capsys):
    import summarize_eval
    for name, pii, mask in [("a", False, "on"), ("b", True, "on"), ("c", True, "off")]:
        d = tmp_path / name
        d.mkdir()
        (d / "results.json").write_text(json.dumps({"summary": {
            "date": "2026-12-09", "model": "m", "fake_pii": pii, "masking": mask, "bugs": 20, "k": 3,
            "pass@1": 0.5, "pass@3": 0.7, "avg_attempts_when_fixed": 1.4, "avg_seconds": 12.0,
            "total_in_tokens": 1000, "total_out_tokens": 200, "p0_rejections": 1, "canary_detections": 0,
            "risky_code_blocks": 2, "structured_verification_runs": 60, "runs": 60, "llm_errors": 0}}))
    assert summarize_eval.main([str(p) for p in sorted(tmp_path.glob("*/results.json"))]) == 0
    out = capsys.readouterr().out
    for cond in ("기본 (마스킹 ON)", "가짜 PII + 마스킹 ON", "가짜 PII + 마스킹 OFF"):
        assert cond in out
    assert "| 0.500 | 0.700 |" in out
