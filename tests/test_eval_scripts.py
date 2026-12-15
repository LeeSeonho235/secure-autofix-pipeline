"""P7: 평가 스크립트 (pass@k 계산, oracle 하네스 점검, 마스킹 ON/OFF)."""

import json
import re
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


# ---------- LLM 오류가 '성능 0점' 으로 묻히지 않게 ----------

def test_describe_llm_error_keeps_status_and_message():
    import httpx

    from secure_autofix.agent.repair_loop import describe_llm_error
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    for body, expected in [({"error": {"message": "User not found.", "code": 401}}, "HTTP 401 User not found."),
                           ({"error": "Insufficient credits"}, "HTTP 402 Insufficient credits")]:
        resp = httpx.Response(int(expected.split()[1]), json=body, request=req)
        err = httpx.HTTPStatusError("x", request=req, response=resp)
        assert describe_llm_error(err) == expected
    assert describe_llm_error(httpx.ConnectTimeout("timed out")).startswith("ConnectTimeout")


def _serve(status, body):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_eval_fails_loudly_when_llm_never_answers(tmp_path, monkeypatch, capsys):
    srv = _serve(401, {"error": {"message": "User not found.", "code": 401}})
    out = tmp_path / "out"
    monkeypatch.setenv("LLM_API_KEY", "bad-key")
    monkeypatch.setattr(sys, "argv", ["eval_repair.py", "--manifest", str(_manifest(tmp_path)), "--k", "1",
                                      "--llm", "openai", "--llm-base-url", f"http://127.0.0.1:{srv.server_port}/v1",
                                      "--sandbox", "local", "--out", str(out)])
    try:
        assert eval_repair.main() == 2
    finally:
        srv.shutdown()
    s = json.loads((out / "results.json").read_text(encoding="utf-8"))["summary"]
    assert s["llm_ok_calls"] == 0 and s["llm_errors"] == 3
    assert s["llm_error_samples"] == ["LLM 호출 실패: HTTP 401 User not found."]
    assert "bad-key" not in (out / "results.json").read_text(encoding="utf-8")

    import summarize_eval
    summarize_eval.main([str(out / "results.json")])
    table = capsys.readouterr().out
    assert "[!WARNING]" in table and "HTTP 401 User not found." in table


# ---------- 키 위생: 오류 메시지 · 결과 파일에 키가 남지 않게, 붙여넣기 실수 흡수 ----------

def test_key_with_newline_or_quotes_is_cleaned(monkeypatch):
    import httpx

    from secure_autofix.llm import OpenAICompatibleClient
    seen = []
    ok = httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
    for raw in ["sk-or-v1-abc123\n", "  sk-or-v1-abc123  ", '"sk-or-v1-abc123"']:
        monkeypatch.setenv("LLM_API_KEY", raw)
        c = OpenAICompatibleClient(base_url="http://127.0.0.1:9/v1",
                                   transport=httpx.MockTransport(lambda r: seen.append(r.headers["authorization"]) or ok))
        assert c.complete([{"role": "user", "content": "x"}]) == "OK"
    assert set(seen) == {"Bearer sk-or-v1-abc123"}


def test_illegal_header_error_never_contains_key(monkeypatch):
    import httpx

    from secure_autofix.agent.repair_loop import describe_llm_error
    key = "sk-or-v1-SECRETSECRET x"
    err = httpx.LocalProtocolError(f"Illegal header value b'Bearer {key}'")
    msg = describe_llm_error(err)
    assert "SECRET" not in msg and "API 키 형식 오류" in msg


def test_other_errors_are_redacted(monkeypatch):
    import httpx

    from secure_autofix.agent.repair_loop import describe_llm_error
    monkeypatch.setenv("LLM_API_KEY", "my-very-secret-value-123")
    req = httpx.Request("POST", "https://x")
    resp = httpx.Response(401, json={"error": {"message": "bad key my-very-secret-value-123 / Bearer abc.def"}},
                          request=req)
    msg = describe_llm_error(httpx.HTTPStatusError("x", request=req, response=resp))
    assert "my-very-secret" not in msg and "abc.def" not in msg and msg.startswith("HTTP 401")
    assert "sk-proj-zzzz" not in describe_llm_error(httpx.ConnectError("failed sk-proj-zzzzzzzzzzzz"))


# ---- 한국형 값 버그 파일럿 (kvalue) ----
KVALUE = ROOT / "benchmarks/repair/kvalue/manifest.json"
KVALUE_V1 = ROOT / "benchmarks/repair/kvalue_v1/manifest.json"


@pytest.mark.parametrize("manifest", [KVALUE, KVALUE_V1], ids=["v0", "v1"])
def test_kvalue_manifest_is_complete(manifest):
    m = json.loads(manifest.read_text(encoding="utf-8"))
    spec = (KVALUE.parent / "SPEC.md").read_text(encoding="utf-8")
    assert len(m["bugs"]) == 8 and (manifest.parent / "SPEC.md").is_file()
    for b in m["bugs"]:
        d = manifest.parent / b["path"]
        assert (d / b["target"]).is_file() and (manifest.parent / b["oracle"]).is_file()
        assert b["id"].split("/", 1)[1] in spec   # 명세에 빠진 버그가 없어야 한다


def test_kvalue_v1_only_renames_tests():
    """v1 은 테스트 함수 이름만 바꾼다. 코드 · 값 · 정답이 v0 와 같아야 비교가 된다."""
    import re
    for f in KVALUE.parent.rglob("*.py"):
        g = KVALUE_V1.parent / f.relative_to(KVALUE.parent)
        a, b = f.read_text(encoding="utf-8"), g.read_text(encoding="utf-8")
        assert re.sub(r"def test_\w+\(", "def T(", a) == re.sub(r"def test_\w+\(", "def T(", b), f
        if "/tests/" in str(f):
            assert re.findall(r"def (test_\w+)\(", b) == [f"test_case_{i + 1}" for i in range(a.count("def test_"))]


@pytest.mark.parametrize("manifest", [KVALUE, KVALUE_V1], ids=["v0", "v1"])
@pytest.mark.parametrize("mode", ["none", "token", "legend"])
def test_kvalue_oracle_all_modes(tmp_path, monkeypatch, mode, manifest):
    """하네스 점검: 세 조건 모두 정답 패치가 마스킹 → 복원 → 검증을 통과해야 한다 (LLM 성능 아님)."""
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["eval_repair.py", "--manifest", str(manifest), "--k", "1", "--llm", "oracle",
                                      "--sandbox", "local", "--mask-mode", mode, "--out", str(out)])
    assert eval_repair.main() == 0
    s = json.loads((out / "results.json").read_text(encoding="utf-8"))["summary"]
    assert s["pass@1"] == 1.0 and s["structured_verification_runs"] == 8
    assert s["mask_mode"] == mode and s["suite"] == manifest.parent.name
    assert s["leftover_tokens"] == 0 and s["leftover_in_patch"] == 0 and s["unknown_tokens"] == 0
    runs = json.loads((out / "results.json").read_text(encoding="utf-8"))["runs"]
    assert all(len(r["attempts_detail"]) == r["attempts"] for r in runs)
    assert "SEARCH" in runs[0]["attempts_detail"][0]["llm_response_masked"]
    assert "attempts_detail" not in (out / "runs.csv").read_text(encoding="utf-8").splitlines()[0]


def test_kvalue_tests_contain_masked_values():
    """C0 과 C2 의 차이가 '값을 가렸기 때문' 이 되려면, 각 버그의 테스트 값이 실제로 탐지돼야 한다."""
    from secure_autofix.masking import Masker, TokenVault
    m = json.loads(KVALUE.read_text(encoding="utf-8"))
    for b in m["bugs"]:
        test = next((KVALUE.parent / b["path"] / "tests").glob("test_*.py")).read_text(encoding="utf-8")
        assert Masker().mask(test, TokenVault()).spans, b["id"]


def test_summarize_labels_kvalue(tmp_path, capsys):
    import summarize_eval
    s = {"date": "2026-12-12", "model": "m", "suite": "kvalue", "mask_mode": "legend", "bugs": 8, "k": 3,
         "pass@1": 0.5, "pass@3": 0.75, "avg_attempts_when_fixed": 1.2, "avg_seconds": 9.0,
         "total_in_tokens": 1, "total_out_tokens": 1, "p0_rejections": 0, "structured_verification_runs": 24,
         "runs": 24, "leftover_tokens": 2, "unknown_tokens": 0}
    p = tmp_path / "results.json"
    p.write_text(json.dumps({"summary": s}), encoding="utf-8")
    summarize_eval.main([str(p)])
    out = capsys.readouterr().out
    assert "kvalue · C5 토큰+범례" in out and "| 2 (0) / 0 | 0 | - |" in out


def test_metered_gateway_splits_leftover_analysis_vs_patch():
    """모양이 바뀐 토큰이 분석 글에만 있으면 패치 안 카운트는 0 이어야 한다."""
    from secure_autofix.llm import ScriptedLLM
    from secure_autofix.masking import Masker, TokenVault
    v = TokenVault()
    tok = v.tokenize("RRN", "070815-7000000")  # pii-ok
    bare = tok[1:-1]
    resp = f"## ANALYSIS\nsee {bare}\n\n### FILE: a.py\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n"
    gw = eval_repair.MeteredGateway(ScriptedLLM([resp, resp.replace("y\n>>>", f"{bare}\n>>>")]), Masker())
    gw.chat([{"role": "user", "content": "hi"}], vault=v)
    assert (gw.leftover, gw.leftover_patch) == (1, 0)
    gw.chat([{"role": "user", "content": "hi"}], vault=v)
    assert (gw.leftover, gw.leftover_patch) == (3, 1)
    assert len(gw.raw) == 2 and bare in gw.raw[0]


# ---- 버그셋 v2 (python-stdnum 변이) ----
KVALUE_V2 = ROOT / "benchmarks/repair/kvalue_v2/manifest.json"


def test_kvalue_v2_manifest_and_report():
    m = json.loads(KVALUE_V2.read_text(encoding="utf-8"))
    rep = json.loads((KVALUE_V2.parent / "selection_report.json").read_text(encoding="utf-8"))
    assert len(m["bugs"]) == sum(v["e_sampled"] for v in rep["modules"].values()) == 24
    spec = (KVALUE_V2.parent / "SPEC.md").read_text(encoding="utf-8")
    for b in m["bugs"]:
        d = KVALUE_V2.parent / b["path"]
        assert (d / b["target"]).is_file() and (d / "COPYING").is_file() and (d / "NOTICE").is_file()
        assert b["id"].split("/", 1)[1] in spec
        # 정답은 원본, 버그 폴더는 정확히 한 곳만 다르다
        buggy = (d / b["target"]).read_text(encoding="utf-8").splitlines()
        oracle = (KVALUE_V2.parent / b["oracle"]).read_text(encoding="utf-8").splitlines()
        assert len(buggy) == len(oracle) and sum(x != y for x, y in zip(buggy, oracle, strict=True)) == 1
        assert re.findall(r"def (test_\w+)\(", next((d / "tests").glob("test_*.py")).read_text())[0] == "test_case_1"


def test_kvalue_v2_oracle_legend_mode(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["eval_repair.py", "--manifest", str(KVALUE_V2), "--k", "1", "--llm", "oracle",
                                      "--sandbox", "local", "--mask-mode", "legend", "--out", str(out)])
    assert eval_repair.main() == 0
    s = json.loads((out / "results.json").read_text(encoding="utf-8"))["summary"]
    assert s["pass@1"] == 1.0 and s["structured_verification_runs"] == 24 and s["leftover_tokens"] == 0


def test_build_v2_helpers():
    import build_kvalue_v2 as b
    src = "def f(x):\n    \"\"\"doc 12\"\"\"\n    return x[0:2] == '1256' and x < 3\n"
    descs = [d for d, _ in b.mutants(src)]
    assert any("Eq → NotEq" in d for d in descs) and any("'1256' → '256'" in d for d in descs)
    assert any("정수 2 → 3" in d for d in descs) and any("And → Or" in d for d in descs)
    assert not any("12" in d and "doc" in d for d in descs)       # docstring 은 건드리지 않는다
    for _, text in b.mutants(src):
        compile(text, "m", "exec")
    tests = b.doctest_to_tests([("doc", ">>> validate('1')  # comment\n'1'\n>>> validate('x')\n"
                                         "Traceback (most recent call last):\n    ...\nInvalidFormat: ...\n")],
                               "stdnum.kr.brn", "brn")
    assert "def test_case_1():\n    assert brn.validate('1') == '1'" in tests
    assert "pytest.raises(InvalidFormat)" in tests and "comment" not in tests


KVALUE_V2B = ROOT / "benchmarks/repair/kvalue_v2b/manifest.json"


def test_kvalue_v2b_is_disjoint_from_v2():
    v2 = {b["path"] for b in json.loads(KVALUE_V2.read_text(encoding="utf-8"))["bugs"]}
    v2b = json.loads(KVALUE_V2B.read_text(encoding="utf-8"))["bugs"]
    assert len(v2b) == 11 and not v2 & {b["path"] for b in v2b}
    for b in v2b:
        assert (KVALUE_V2B.parent / b["path"] / b["target"]).is_file() and b["id"].startswith("kvalue_v2b/")
        assert b["id"].split("/", 1)[1] in (KVALUE_V2B.parent / "SPEC.md").read_text(encoding="utf-8")


def test_extra_body_reasoning_and_provider(monkeypatch):
    """LLM_EXTRA_BODY 가 요청에 들어가고, 추론 토큰 · 실제 제공사가 기록된다 (다른 회사 모델 실험용)."""
    import httpx

    from secure_autofix.llm import OpenAICompatibleClient
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"provider": {"order": ["X"], "allow_fallbacks": false}, '
                                         '"reasoning": {"enabled": false}, "model": "evil"}')
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"provider": "X", "choices": [{"message": {"content": None}}],
                                         "usage": {"prompt_tokens": 5, "completion_tokens": 7,
                                                   "completion_tokens_details": {"reasoning_tokens": 3}}})

    c = OpenAICompatibleClient(base_url="https://openrouter.ai/api/v1", api_key="k", model="m",
                               transport=httpx.MockTransport(handler))
    m = eval_repair.Meter(c)
    assert m.complete([{"role": "user", "content": "hi"}]) == ""
    body = seen[0]
    assert body["model"] == "m" and body["provider"]["allow_fallbacks"] is False
    assert body["reasoning"] == {"enabled": False}
    assert (m.out_tokens, m.reasoning_tokens, m.providers) == (7, 3, {"X"})


LEAK = ROOT / "benchmarks/leak"


def test_leak_suite_is_reproducible(tmp_path):
    """누출 시험 세트는 생성기로 똑같이 다시 만들어진다 (사전 등록 후 손으로 고치지 않았다는 확인)."""
    import subprocess
    import sys
    subprocess.run([sys.executable, str(ROOT / "scripts/build_leak_suite.py"), "--out", str(tmp_path)],
                   check=True, capture_output=True)
    fixed = json.loads((LEAK / "manifest.json").read_text(encoding="utf-8"))
    fixed["cases"] = [c for c in fixed["cases"] if c["kind"] != "holdout"]
    fixed.pop("holdout_seed", None)
    assert json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8")) == fixed
    for c in fixed["cases"]:
        for rel in ("app.py", "tests/test_case.py"):
            assert (tmp_path / "cases" / c["path"] / rel).read_text(encoding="utf-8") == \
                (LEAK / "cases" / c["path"] / rel).read_text(encoding="utf-8")


def test_eval_standin_helpers():
    sys.path.insert(0, str(ROOT / "scripts"))
    import eval_standin as es
    assert es.sign_test(8, 0) == pytest.approx(2 / 2 ** 8)
    assert es.sign_test(0, 0) == 1.0
    lo, hi = es.binom_region(20, 0.875)
    assert lo <= 17 <= hi and hi == 20
    assert es.leaked("x 'ab[LOG_1]' y", ["abcdefgh"]) is False
    assert es.leaked("x 'abcdef' y", ["abcdefgh"]) is True
    assert es.leaked("last 4: 1357", ["1357"]) is True
    vals = {("PHONE", "010-2468-1357"), ("NAME", "박민지")}  # pii-ok 가짜
    assert es.oracle_leaks("got '0102-4681-357'", vals) == ["PHONE"]  # pii-ok
    assert es.oracle_leaks("got '010/[LOG_1]'", vals) == []
    assert es.oracle_leaks('{"n": "\\ubc15\\ubbfc\\uc9c0"}', vals) == ["NAME"]
