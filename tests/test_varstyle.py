"""C2n · C2v (docs/prereg/2026-12-15-misconception.md) 단위 테스트."""

from secure_autofix.llm import ScriptedLLM
from secure_autofix.masking import Masker, TokenVault
from secure_autofix.masking.varstyle import NOTE, VarStyle
from secure_autofix.proxy import SecureGateway

TEST_SRC = '''def test_case_2():
    assert normalize_phone("+82-10-2468-1357") == "010-2468-1357"
'''  # pii-ok 가짜


def _sent(llm):
    return "\n".join(m["content"] for m in llm.calls[0])


def test_var_style_quoted_and_standalone():
    v = TokenVault()
    t1, t2 = v.tokenize("PHONE", "+82-10-2468-1357"), v.tokenize("PHONE", "010-2468-1357")  # pii-ok
    text = f'f("{t1}") == \'{t2}\'\n  - {t2}\n  msg="tel {t1}"'
    style = VarStyle()
    out = style.to_vars(text, text)
    assert out == f'f(PHONE_1) == PHONE_2\n  - PHONE_2\n  msg="tel {t1}"'
    assert style.from_vars("x = PHONE_1; y = PHONE_2") == f'x = "{t1}"; y = \'{t2}\''
    assert style.declaration() == "# PHONE_1, PHONE_2: constants defined in a fixtures module that is not shown."


def test_var_style_skips_name_collision():
    v = TokenVault()
    t1 = v.tokenize("PHONE", "010-2468-1357")  # pii-ok
    text = f'PHONE_1 = load()\nassert f("{t1}")'
    assert VarStyle().to_vars(text, text) == text


def test_var_style_longer_names_first():
    style = VarStyle(original={"PHONE_1": "'[PHONE_1_aaaaaa]'", "PHONE_10": "'[PHONE_10_aaaaaa]'"})
    assert style.from_vars("PHONE_10 PHONE_1") == "'[PHONE_10_aaaaaa]' '[PHONE_1_aaaaaa]'"


def test_gateway_var_mode_sends_names_and_restores_values():
    llm = ScriptedLLM(["## ANALYSIS\nx\n\nuse PHONE_2 here"])
    gw = SecureGateway(llm, Masker(), token_style="var")
    resp = gw.chat([{"role": "user", "content": TEST_SRC}], vault=TokenVault())
    sent = _sent(llm)
    assert "normalize_phone(PHONE_1) == PHONE_2" in sent
    assert sent.startswith("# PHONE_1, PHONE_2: constants")
    assert "2468" not in sent and "[PHONE_" not in sent                      # pii-ok 값도 토큰도 안 나감
    assert resp.text.endswith('use "010-2468-1357" here')                     # pii-ok 이름 → 원래 값(따옴표 포함)


def test_gateway_note_mode_adds_fixed_note_only():
    llm = ScriptedLLM(["ok"])
    SecureGateway(llm, Masker(), legend="note").chat([{"role": "user", "content": TEST_SRC}], vault=TokenVault())
    sent = _sent(llm)
    assert sent.startswith(NOTE) and "[PHONE_1_" in sent and "shape" not in sent and "2468" not in sent  # pii-ok
