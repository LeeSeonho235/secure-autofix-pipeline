"""C5 토큰 범례: 구조 정보는 주고, 원래 값은 주지 않는다."""

import re

from secure_autofix.llm import ScriptedLLM
from secure_autofix.masking import Masker, TokenVault
from secure_autofix.masking.legend import build_legend, card_brand, describe, luhn_ok
from secure_autofix.proxy.gateway import SecureGateway

PHONE_INTL = "+82-10-3456-7890"  # pii-ok (테스트용 가짜 값)
RRN_NO_HYPHEN = "8805152100000"  # pii-ok
RRN_FOREIGN = "070815-7000000"  # pii-ok
AMEX = "378282246310005"  # pii-ok (공개 테스트 번호)
MC2 = "2223 0031 2200 3222"  # pii-ok (공개 테스트 번호)
EMAIL_UP = "Seoyeon.Park@ACME.CO.KR"  # pii-ok


def test_phone_shape_keeps_only_public_prefix():
    d = describe("PHONE", PHONE_INTL)
    assert "mobile" in d and "country code +82 written: yes" in d
    assert "shape +82-10-NNNN-NNNN" in d
    assert "3456" not in d and "7890" not in d


def test_landline_area_code():
    d = describe("PHONE", "02-3123-4567")  # pii-ok
    assert "landline" in d and "area code 02" in d and "shape 02-NNNN-NNNN" in d
    assert "3123" not in d


def test_rrn_hides_birth_date_and_gender():
    d = describe("RRN", RRN_NO_HYPHEN)
    assert "no hyphen" in d and "birth date valid: yes" in d and "domestic" in d
    assert "880515" not in d and "male" not in d


def test_rrn_foreign_and_invalid_date():
    assert "foreign registration" in describe("RRN", RRN_FOREIGN)
    assert "birth date valid: no" in describe("RRN", "880230-1000000")  # pii-ok (2월 30일)


def test_rrn_legend_has_no_contested_check_digit():
    """외국인등록번호 검증식은 자료마다 달라 판정을 주지 않는다 (속성 목록 v2)."""
    for v in ("940624-5149547", "900101-1000000"):  # pii-ok (python-stdnum 공개 예시 / 가짜 값)
        assert "check digit" not in describe("RRN", v)


def test_card_brand_and_luhn():
    assert card_brand("2223003122003222") == "mastercard"
    assert card_brand("378282246310005") == "amex"
    assert luhn_ok("378282246310005") and not luhn_ok("4111111111111112")
    d = describe("CARD", MC2)
    assert "brand mastercard" in d and "shape NNNN NNNN NNNN NNNN" in d and "2223" not in d


def test_email_hides_domain_name():
    d = describe("EMAIL", EMAIL_UP)
    assert "uppercase in domain: yes" in d and "TLD .CO.KR" in d
    assert "ACME" not in d and "Seoyeon" not in d


def test_unknown_shape_falls_back():
    assert describe("PHONE", "??") == "kind phone; 2 chars"
    assert describe("NAME", "김민준") == "kind name; 3 chars"  # pii-ok


def test_legend_lists_only_given_tokens_once():
    v = TokenVault()
    t1, t2 = v.tokenize("PHONE", PHONE_INTL), v.tokenize("CARD", AMEX)
    legend = build_legend(v, [t2, t2, "[PHONE_9_ffffff]"])
    assert legend.count("\n") == 1 and t2[1:-1] in legend and t1[1:-1] not in legend
    assert build_legend(v, []) == ""


def test_gateway_legend_prepends_and_restores():
    text = f'assert normalize_phone("{PHONE_INTL}") == "010-3456-7890"'  # pii-ok
    llm = ScriptedLLM(["ok"])
    gw = SecureGateway(llm, Masker(), legend=True)
    v = TokenVault()
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": text}]
    masked, _ = gw.mask_messages(msgs, v)
    assert masked[0]["content"] == "sys"
    head, body = masked[1]["content"].split("\n\n", 1)
    assert head.startswith("[Placeholder legend]")
    assert len(re.findall(r"PHONE_\d_[0-9a-f]{6}:", head)) == 2
    assert PHONE_INTL not in masked[1]["content"] and "3456" not in masked[1]["content"]
    assert re.fullmatch(r'assert normalize_phone\("\[PHONE_1_\w{6}\]"\) == "\[PHONE_2_\w{6}\]"', body)
    # 토큰 형식이 그대로라 복원 경로는 바뀌지 않는다
    tok = re.search(r"\[PHONE_1_\w{6}\]", body).group(0)
    gw2 = SecureGateway(ScriptedLLM([f"use {tok}"]), Masker(), legend=True)
    resp = gw2.chat(msgs, vault=v)
    assert resp.text == f"use {PHONE_INTL}" and resp.leftover_tokens == 0


def test_gateway_without_legend_unchanged():
    gw = SecureGateway(ScriptedLLM(["ok"]), Masker())
    masked, _ = gw.mask_messages([{"role": "user", "content": f"x {PHONE_INTL}"}], TokenVault())
    assert "[Placeholder legend]" not in masked[0]["content"]


def test_gateway_legend_skipped_when_nothing_masked():
    gw = SecureGateway(ScriptedLLM(["ok"]), Masker(), legend=True)
    masked, _ = gw.mask_messages([{"role": "user", "content": "nothing here"}], TokenVault())
    assert masked[0]["content"] == "nothing here"


# ---- 사업자등록번호 (BRN) ----
def test_brn_detected_with_separators_or_context():
    from secure_autofix.masking.detectors import _brn_ok
    assert _brn_ok("116-82-00276") and _brn_ok("2098206382")  # python-stdnum 공개 예시
    assert not _brn_ok("100-86-08983") and not _brn_ok("116-82-00277")
    m = Masker()
    assert "[BRN_1_" in m.mask("validate('116-82-00276')", TokenVault()).text
    assert "[BRN_1_" in m.mask("x 317 - 81 - 11175 y", TokenVault()).text
    assert "[BRN_1_" in m.mask("사업자번호 2098206382", TokenVault()).text
    # 문맥 없는 10자리 숫자와 검증 자리가 틀린 값은 가리지 않는다
    assert m.mask("order 2098206382", TokenVault()).text == "order 2098206382"
    assert m.mask("116-82-00277", TokenVault()).text == "116-82-00277"


def test_brn_legend():
    d = describe("BRN", "116-82-00276")
    assert d == "shape NNN-NN-NNNNN; 10 digits; check digit valid: yes" and "00276" not in d


def test_proxy_legend_is_opt_in(monkeypatch):
    from secure_autofix.proxy.app import create_app
    monkeypatch.delenv("PROXY_LEGEND", raising=False)
    app = create_app(llm=ScriptedLLM(["ok"]), insecure_no_auth=True)
    assert app.state.gateway.legend is False
    monkeypatch.setenv("PROXY_LEGEND", "1")
    app = create_app(llm=ScriptedLLM(["ok"]), insecure_no_auth=True)
    assert app.state.gateway.legend is True


def test_repair_cli_legend_flag():
    from secure_autofix.cli import build_parser
    p = build_parser()
    assert p.parse_args(["repair", "--test-cmd", "x"]).legend is True
    assert p.parse_args(["repair", "--test-cmd", "x", "--no-legend"]).legend is False
    assert p.parse_args(["proxy", "--legend"]).legend is True


# ---- C6: 구조만 범례 (속성 빼기 실험) ----
def test_shape_legend_drops_semantic_attributes():
    from secure_autofix.masking.legend import describe
    assert describe("RRN", RRN_FOREIGN, "shape") == "shape NNNNNN-NNNNNNN; 13 digits"   # 등록 종류 · G 범위 없음
    assert describe("CARD", MC2, "shape") == "shape NNNN NNNN NNNN NNNN; 16 digits"      # 브랜드 · Luhn 없음
    assert describe("PHONE", PHONE_INTL, "shape") == "shape +82-10-NNNN-NNNN; 12 digits"
    d = describe("EMAIL", EMAIL_UP, "shape")
    assert d.startswith("shape Aaaaaaa.Aaaa@") and "ACME" not in d and "Seoyeon" not in d


def test_gateway_shape_legend():
    gw = SecureGateway(ScriptedLLM(["ok"]), Masker(), legend="shape")
    masked, _ = gw.mask_messages([{"role": "user", "content": f"x {RRN_FOREIGN}"}], TokenVault())
    head = masked[0]["content"].split("\n\n", 1)[0]
    assert "shape NNNNNN-NNNNNNN" in head and "foreign" not in head and "valid" not in head
