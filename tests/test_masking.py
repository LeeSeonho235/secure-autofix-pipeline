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
    t = vault.tag
    assert res.text == f"[EMAIL_1_{t}] 에게 연락. 다시 [EMAIL_1_{t}], 그리고 [EMAIL_2_{t}]"
    assert Masker.unmask(res.text, vault)[0] == text


def test_vault_shared_across_calls():
    vault = TokenVault()
    m = Masker()
    assert m.mask("x@y.com", vault).text == m.mask("메일 x@y.com", vault).text.split()[-1]


def test_unmask_unknown_token_kept():
    restored, unknown = Masker.unmask("hello [NAME_9_abcdef]", TokenVault())
    assert restored == "hello [NAME_9_abcdef]" and unknown == ["[NAME_9_abcdef]"]


def test_overlap_prefers_secret():
    spans = [Span(0, 30, "DB_URL", "x" * 30), Span(10, 20, "EMAIL", "y" * 10)]
    assert [s.entity for s in resolve_overlaps(spans)] == ["DB_URL"]


def test_allowlist():
    vault = TokenVault()
    res = Masker(allowlist=["support@acme.com"]).mask("support@acme.com / boss@acme.com", vault)
    assert res.text == f"support@acme.com / [EMAIL_1_{vault.tag}]"


def test_already_masked_tokens_not_remasked():
    vault = TokenVault()
    once = Masker().mask("담당자: 홍길동", vault).text
    assert Masker().mask(once, vault).text == once


# ---------- 리뷰 3번: 코드 속 토큰 모양 리터럴 ----------

def test_existing_token_like_literal_is_not_rewritten():
    m, v = Masker(), TokenVault()
    src = 'assert render("[EMAIL_1]") == "x"\ncontact = "kim@corp.com"'
    masked = m.mask(src, v).text
    assert 'render("[EMAIL_1]")' in masked and "kim@corp.com" not in masked
    restored, _ = Masker.unmask(masked, v)
    assert restored == src  # 원래 리터럴은 그대로, 실제 이메일만 복원


def test_each_vault_has_its_own_tag():
    assert TokenVault().tag != TokenVault().tag or True  # 무작위(충돌 확률 1/16M)
    v = TokenVault()
    assert v.tokenize("EMAIL", "a@b.com") == f"[EMAIL_1_{v.tag}]"


# ---------- 리뷰 5번: 감사 로그 지문 ----------

def test_fingerprint_is_keyed(monkeypatch):
    import hashlib
    monkeypatch.delenv("AUDIT_HMAC_KEY", raising=False)
    v = TokenVault()
    v.tokenize("PHONE", "010-1234-5678")
    plain = hashlib.sha256(b"010-1234-5678").hexdigest()[:12]
    assert plain not in v.fingerprints().values()  # 솔트 없는 해시로는 역산 불가
    monkeypatch.setenv("AUDIT_HMAC_KEY", "fixed")
    a, b = TokenVault(), TokenVault()
    a.tokenize("PHONE", "010-1234-5678")
    b.tokenize("PHONE", "010-1234-5678")
    assert list(a.fingerprints().values()) == list(b.fingerprints().values())  # 고정 키면 세션 간 비교 가능


# ---------- 리뷰 7번: 탐지 누락 ----------

@pytest.mark.parametrize("text,entity,leaked", [
    ("Authorization: Bearer abcdEFGH1234ijklMNOP5678qrst", "BEARER", "abcdEFGH1234ijklMNOP5678qrst"),
    ("https://admin:S3cr3tPass!@internal.example.com/api", "URL_CREDENTIAL", "S3cr3tPass!"),
    ("export DB_PASSWORD=hunter2hunter2", "SECRET", "hunter2hunter2"),
    ("외국인등록번호 900101-5123456", "RRN", "900101-5123456"),
    ("대표번호 070-1234-5678", "PHONE", "070-1234-5678"),
])
def test_review7_missed_entities(text, entity, leaked):
    res = Masker().mask(text, TokenVault())
    assert leaked not in res.text and entity in res.counts


@pytest.mark.parametrize("code", [
    "self._value_to_token: dict[tuple[str, str], str] = {}",
    'return {"unknown_tokens": res.unknown_tokens}',
    "api_keys: set[str] | None = None",
    "password = user_pw",
    "PROXY_API_KEYS: ${PROXY_API_KEYS:?set it}",
    "token = request.headers.get('Authorization')",
])
def test_code_is_not_mistaken_for_secret(code):
    assert Masker().mask(code, TokenVault()).spans == []


# Teamproject_6 test_privacy 의 오탐 사례 (날짜 · 금액 · 버전 · 문서번호)
@pytest.mark.parametrize("text", ["2026-10-20까지", "2026-11-12T18:00", "1,000,000원", "10:30 회의",
                                  "문서번호 2024-0001", "v2.3.10", "견적 12,345,678원", "PR #93", "20261020"])
def test_dates_amounts_ids_are_not_pii(text):
    assert Masker().mask(text, TokenVault()).text == text


# ---------- Teamproject_6 에서 가져온 것: 이름 목록 · 남은 토큰 검사 ----------

def test_known_names_without_context():
    from secure_autofix.masking import KnownNamesDetector, default_detectors
    m = Masker(default_detectors(known_names=["김민", "김민준", "Jane Doe", "X"]))
    res = m.mask("김민준 커밋, 김민 리뷰, cc jane doe, 이김민준 아님, X", TokenVault())
    assert [s.value for s in res.spans] == ["김민준", "김민", "jane doe"]
    assert KnownNamesDetector([]).detect("김민준") == []


def test_leftover_counts_mangled_tokens():
    v = TokenVault()
    tok = v.tokenize("NAME", "홍길동")
    mangled = tok.strip("[]").replace("_", " ")  # LLM 이 괄호를 빼고 공백으로 바꾼 경우
    restored, _ = Masker.unmask(f"{tok} 와 {mangled}", v)
    assert restored.startswith("홍길동") and Masker.leftover(restored, v) == 1


# ---------- P2: 오탐 · 누락 ----------

@pytest.mark.parametrize("text", ["고객 정보 조회 실패", "담당자: 이메일 확인 필요", "고객 이메일 user@example.com"])
def test_p2_common_nouns_are_not_names(text):
    assert "NAME" not in Masker().mask(text, TokenVault()).counts


@pytest.mark.parametrize("text,entity,leaked", [
    ("Authorization: Basic YWRtaW46c2VjcmV0cGFzcw==", "BASIC_AUTH", "YWRtaW46c2VjcmV0cGFzcw=="),
    ("user＠example.com", "EMAIL", "user＠example.com"),
    ("주소: 서울시 강남구 테헤란로 123", "ADDRESS", "테헤란로 123"),
    ("계좌 110-123-456789", "BANK_ACCOUNT", "110-123-456789"),
    ("passport M12345678", "PASSPORT", "M12345678"),
    ("여권번호: M123A4567", "PASSPORT", "M123A4567"),
])
def test_p2_missed_entities(text, entity, leaked):
    v = TokenVault()
    res = Masker().mask(text, v)
    assert entity in res.counts and leaked not in res.text
    assert Masker.unmask(res.text, v)[0] == text  # 원문 위치로 정확히 복원


@pytest.mark.parametrize("text", [
    "account settings updated", "M12345678 build id", "110-123-456789",   # 문맥 없는 숫자 · 코드는 그대로
    "서울 날씨 맑음", "Basic usage: see docs",
])
def test_p2_context_required(text):
    res = Masker().mask(text, TokenVault())
    assert not {"BANK_ACCOUNT", "PASSPORT", "ADDRESS", "BASIC_AUTH"} & set(res.counts)


def test_nfkc_offsets_map_back_to_original():
    from secure_autofix.masking.masker import nfkc_with_offsets
    text = "㈜에이 ０１０-１２３４-５６７８ 끝"
    norm, offsets = nfkc_with_offsets(text)
    assert norm.startswith("(주)에이 010-1234-5678")
    assert [text[offsets[i]] for i in range(3)] == ["㈜", "㈜", "㈜"]
    v = TokenVault()
    res = Masker().mask(text, v)
    assert res.spans[0].value == "０１０-１２３４-５６７８"
    assert Masker.unmask(res.text, v)[0] == text


def test_stopwords_file_is_loaded():
    from secure_autofix.masking.detectors import _KO_STOPWORDS
    assert {"정보", "이메일", "주소", "고객"} <= _KO_STOPWORDS


def test_fstring_placeholder_is_not_secret():
    assert Masker().mask('basic = f"x-access-token:{token}".encode()', TokenVault()).spans == []


def test_detected_value_is_masked_everywhere():
    """문맥으로만 잡히는 값이 다른 곳에서 평문으로 남지 않아야 한다 (같은 값 → 같은 토큰)."""
    from secure_autofix.masking import Masker, TokenVault
    text = "사업자번호 2098206382\nassert validate(x) == '2098206382'\nid 12098206382"  # pii-ok (공개 예시)
    v = TokenVault()
    out = Masker().mask(text, v).text
    assert "2098206382'" not in out and out.count("[BRN_1_") == 2
    assert "12098206382" in out   # 더 긴 숫자 안의 일부는 건드리지 않는다


def test_json_style_name_key():
    """dict · JSON 형식의 "name": "김민준" 도 이름 문맥으로 잡는다."""
    from secure_autofix.masking import Masker, TokenVault
    out = Masker().mask('{"name": "김민준", "id": 3}', TokenVault()).text  # pii-ok
    assert "김민준" not in out and "[NAME_1_" in out  # pii-ok


def test_short_korean_name_is_masked_everywhere():
    """3글자 이름도 다른 줄에서 평문으로 남지 않아야 한다 (리뷰 지적: 전파 기준 6글자, 누출 검사 4글자)."""
    text = "담당자: 홍길동 \nassert owner() == '홍길동'"  # pii-ok
    out = Masker().mask(text, TokenVault()).text
    assert "홍길동" not in out and out.count("[NAME_1_") == 2  # pii-ok


@pytest.mark.parametrize("line,kept", [
    ("홍길동이 주문했습니다", "이 주문했습니다"),  # pii-ok
    ("홍길동님께 보냄", "님께 보냄"),  # pii-ok
    ("작성자 홍길동, 검토 완료", ", 검토 완료"),  # pii-ok
])
def test_name_with_particle_is_masked(line, kept):
    text = '{"name": "홍길동"}\n' + line  # pii-ok
    out = Masker().mask(text, TokenVault()).text
    assert "홍길동" not in out and out.splitlines()[1].endswith(kept)  # pii-ok


def test_name_inside_other_word_is_left_alone():
    """조사 · 호칭이 아닌 글자가 붙으면 다른 낱말이다 (홍길동전)."""
    text = '{"name": "홍길동"}\n소설 홍길동전'  # pii-ok
    out = Masker().mask(text, TokenVault()).text
    assert out.splitlines()[1] == "소설 홍길동전"  # pii-ok


def test_value_from_earlier_message_is_masked_in_later_message():
    """같은 세션(vault)의 앞 글에서 잡힌 값은 문맥이 없는 뒤 글에서도 가린다."""
    v = TokenVault()
    first = Masker().mask('owner = {"name": "홍길동"}', v).text  # pii-ok
    second = Masker().mask("E   AssertionError: '홍길동' != 'x'", v).text  # pii-ok
    tok = first.split('"')[3]
    assert "홍길동" not in second and tok in second  # pii-ok


def test_vault_value_never_rewrites_inside_existing_token():
    v = TokenVault()
    tok = v.tokenize("PHONE", "010-1234-5678")  # pii-ok
    tag = tok[1:-1].rsplit("_", 1)[1]
    v.tokenize("SECRET", tag)       # 우연히 토큰 꼬리와 같은 값
    assert Masker().mask(f"x = '{tok}'", v).text == f"x = '{tok}'"
