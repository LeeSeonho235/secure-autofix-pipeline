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
