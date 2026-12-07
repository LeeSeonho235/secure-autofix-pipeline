import pytest

from secure_autofix.masking import (
    KeyValueSecretDetector,
    KoreanNameContextDetector,
    Masker,
    RegexDetector,
    TokenVault,
)
from secure_autofix.masking.detectors import Span
from secure_autofix.masking.masker import resolve_overlaps


def entities(text, detector=None):
    d = detector or RegexDetector()
    return {(s.entity, s.value) for s in d.detect(text)}


@pytest.mark.parametrize("text,entity,value", [
    ("연락처 010-1234-5678 로", "PHONE", "010-1234-5678"),
    ("call 01012345678", "PHONE", "01012345678"),
    ("+82-10-1234-5678", "PHONE", "+82-10-1234-5678"),
    ("대표번호 02-123-4567", "PHONE", "02-123-4567"),
    ("mail gildong@acme.co.kr now", "EMAIL", "gildong@acme.co.kr"),
    ("key=AKIAIOSFODNN7EXAMPLE", "AWS_ACCESS_KEY", "AKIAIOSFODNN7EXAMPLE"),
    ("ghp_abcdefghijklmnopqrstuvwxyz0123456789", "GITHUB_TOKEN", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"),
    ("OPENAI=sk-proj-abcDEF1234567890abcdefXYZ", "API_KEY", "sk-proj-abcDEF1234567890abcdefXYZ"),
    ("주민번호 900101-1234567", "RRN", "900101-1234567"),
    ("card 4111 1111 1111 1111", "CARD", "4111 1111 1111 1111"),
    ("host 10.0.3.12 down", "IP", "10.0.3.12"),
    ("postgresql://admin:pw1234@db:5432/x", "DB_URL", "postgresql://admin:pw1234@db:5432/x"),
])
def test_regex_positive(text, entity, value):
    assert (entity, value) in entities(text)


@pytest.mark.parametrize("text", [
    "version 1.2.3.4 build",            # 버전 문자열 (IP 처럼 보이지만 0-255 범위 → 탐지될 수 있으므로 아래 allowlist 로 확인)
    "listen 127.0.0.1:8000",
    "card 1234 5678 9012 3456",         # Luhn 실패
    "date 991399-1234567",              # 13월 → 주민번호 아님
    "for i in range(10): x = 12345678",
])
def test_regex_negative(text):
    found = {e for e, _ in entities(text)}
    assert not found & {"CARD", "RRN", "PHONE"}
    assert ("IP", "127.0.0.1") not in entities(text)


def test_kv_secret_detects_value_only():
    d = KeyValueSecretDetector()
    spans = d.detect('DB_PASSWORD = "h7Gq!2kLp9"\npassword = os.getenv("PW")\ntoken = None')
    assert [s.value for s in spans] == ["h7Gq!2kLp9"]


def test_korean_name_context():
    d = KoreanNameContextDetector()
    vals = {s.value for s in d.detect("담당자: 홍길동, 김철수님께 전달. 고객님 안녕하세요. 작성자=박지민")}
    assert {"홍길동", "김철수", "박지민"} <= vals
    assert "고객님" not in vals


def test_roundtrip_and_consistent_tokens():
    text = "a@b.com 에게 연락. 다시 a@b.com, 그리고 c@d.com"
    vault = TokenVault()
    res = Masker().mask(text, vault)
    assert res.text == "[EMAIL_1] 에게 연락. 다시 [EMAIL_1], 그리고 [EMAIL_2]"
    assert Masker.unmask(res.text, vault)[0] == text


def test_vault_shared_across_calls():
    vault = TokenVault()
    m = Masker()
    assert m.mask("x@y.com", vault).text == m.mask("메일 x@y.com", vault).text.split()[-1]


def test_unmask_unknown_token_kept():
    restored, unknown = Masker.unmask("hello [NAME_9]", TokenVault())
    assert restored == "hello [NAME_9]" and unknown == ["[NAME_9]"]


def test_overlap_prefers_secret():
    spans = [Span(0, 30, "DB_URL", "x" * 30), Span(10, 20, "EMAIL", "y" * 10)]
    assert [s.entity for s in resolve_overlaps(spans)] == ["DB_URL"]


def test_allowlist():
    res = Masker(allowlist=["support@acme.com"]).mask("support@acme.com / boss@acme.com", TokenVault())
    assert res.text == "support@acme.com / [EMAIL_1]"


def test_already_masked_tokens_not_remasked():
    vault = TokenVault()
    once = Masker().mask("담당자: 홍길동", vault).text
    assert Masker().mask(once, vault).text == once
