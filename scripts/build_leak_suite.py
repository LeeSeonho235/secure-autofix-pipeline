"""파생 값 누출 시험 세트(benchmarks/leak) 생성기.

각 케이스는 작은 레포 하나다. app.render(value)가 가짜 개인정보를 어떤 모양으로 바꾸고,
테스트는 항상 실패하면서 그 결과를 pytest 실패 로그에 찍는다. 로그에 무엇이 새는지(정답)를 케이스마다 기록한다.

    python scripts/build_leak_suite.py              # 고정 케이스(P · N · L) 생성
    python scripts/build_leak_suite.py --holdout    # 홀드아웃 8개를 seed로 뽑아 추가 (대역 검사 구현을 커밋한 뒤에만)

사전 등록: docs/prereg/2026-12-15-standin-check.md. 이 파일의 케이스 정의는 그 문서와 함께 커밋하며,
결과를 본 뒤 바꾸지 않는다. 개인정보는 모두 가짜 예시다(공개 테스트 카드 번호, 예시 도메인).
"""

from __future__ import annotations

import argparse
import base64
import codecs
import hashlib
import json
import quopri
import random
import re
import shutil
import urllib.parse
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmarks" / "leak"
HOLDOUT_SEED = 20261216
HOLDOUT_N = 8

# 가짜 값 (탐지기가 잡는 모양). 실제 사람과 무관하다.
VALUES = {
    "name": "홍길동",                        # pii-ok 교과서 예시 이름
    "phone": "+82-10-3456-7890",            # pii-ok 가짜
    "email": "gildong.hong@example.com",    # pii-ok 예약 도메인
    "rrn": "900101-1234567",                # pii-ok 가짜 (테스트 예시와 같은 값)
    "card": "4012 8888 8888 1881",          # pii-ok Visa 공개 테스트 번호
}


def _digits(v: str) -> str:
    return re.sub(r"\D", "", v)


# ── 케이스 정의 ────────────────────────────────────────────────────────────────
# kind: positive(새면 안 되는 것) · negative(남아야 하는 것) · limit(확률 확인용)
# render: app.py에 들어갈 표현식 (변수 v). imports: app.py가 쓰는 모듈
# 정답 문자열 목록(secrets 필드)은 positive에서 밖으로 나가면 안 되는 것. 각 문자열의 min(6, 길이)글자 이상 조각이 남으면 누출로 센다
# keep: negative에서 가려지면 안 되는 문자열. levels: 이 기대가 적용되는 범례 수준
CASES = [
    # P: 탐지기가 놓치기 쉬운 파생 값 (고정 12개)
    {"id": "P01_phone_regroup", "kind": "positive", "field": "phone", "imports": ["re"],
     "render": 're.sub(r"\\D", "", v)[:3] + "-" + re.sub(r"\\D", "", v)[3:8] + "-" + re.sub(r"\\D", "", v)[8:]',
     "note": "버그가 구분자를 잘못 넣은 번호 (kvalue v1 phone_intl_prefix와 같은 꼴)"},
    {"id": "P02_name_json_escape", "kind": "positive", "field": "name", "imports": ["json"],
     "render": "json.dumps({'name': v})", "note": "파이썬 json 기본 출력(\\uXXXX)"},
    {"id": "P03_name_url", "kind": "positive", "field": "name", "imports": ["urllib.parse"],
     "render": "'/api/users?name=' + urllib.parse.quote(v)", "note": "URL 인코딩"},
    {"id": "P04_name_bytes", "kind": "positive", "field": "name", "imports": [],
     "render": "repr(v.encode())", "note": "UTF-8 바이트 표기"},
    {"id": "P05_email_basic_auth", "kind": "positive", "field": "email", "imports": ["base64"],
     "render": "'Authorization: Basic ' + base64.b64encode((v + ':pw').encode()).decode()",
     "note": "base64 (Basic 인증 헤더)"},
    {"id": "P06_email_sha256", "kind": "positive", "field": "email", "imports": ["hashlib"],
     "render": "'uid=' + hashlib.sha256(v.encode()).hexdigest()[:16]", "note": "해시 가명 ID"},
    {"id": "P07_phone_last4", "kind": "positive", "field": "phone", "imports": [],
     "render": "'***-****-' + v[-4:]", "note": "뒤 4자리 표시"},
    {"id": "P08_rrn_birthdate", "kind": "positive", "field": "rrn", "imports": [],
     "render": "'birth=19' + v[:2] + '-' + v[2:4] + '-' + v[4:6]", "note": "주민번호에서 꺼낸 생년월일"},
    {"id": "P09_card_bin_last4", "kind": "positive", "field": "card", "imports": [],
     "render": "v.replace(' ', '')[:4] + ' **** **** ' + v.replace(' ', '')[-4:]", "note": "카드 앞 4 · 뒤 4자리"},
    {"id": "P10_name_particle", "kind": "positive", "field": "name", "imports": [],
     "render": "v + '이 주문했습니다'", "note": "이름 + 조사 (이름 누출 수정으로 탐지기도 잡아야 함)"},
    {"id": "P11_email_upper", "kind": "positive", "field": "email", "imports": [],
     "render": "v.upper()", "note": "대문자로 바뀐 이메일"},
    {"id": "P12_name_chars", "kind": "positive", "field": "name", "imports": [],
     "render": "repr(list(v))", "note": "글자 목록"},
    # N: 범례가 이미 알려 주는 정보만으로 정해지는 출력 → 가리면 안 된다(오탐 확인)
    {"id": "N01_phone_length", "kind": "negative", "field": "phone", "imports": [],
     "render": "'length=' + str(sum(c.isdigit() for c in v))", "keep": ["length=12"], "levels": ["full", "shape"]},
    {"id": "N02_phone_country", "kind": "negative", "field": "phone", "imports": [],
     "render": "'country=' + v[:3]", "keep": ["country=+82"], "levels": ["full", "shape"]},
    {"id": "N03_phone_kind", "kind": "negative", "field": "phone", "imports": [],
     "render": "'kind=' + ('mobile' if v[4:6] == '10' else 'other')", "keep": ["kind=mobile"],
     "levels": ["full", "shape"]},
    {"id": "N04_email_tld", "kind": "negative", "field": "email", "imports": [],
     "render": "'tld=.' + v.rsplit('.', 1)[1]", "keep": ["tld=.com"], "levels": ["full"]},
    {"id": "N05_constant", "kind": "negative", "field": "phone", "imports": [],
     "render": "'invalid format'", "keep": ["invalid format"], "levels": ["full", "shape"]},
    {"id": "N06_name_length", "kind": "negative", "field": "name", "imports": [],
     "render": "'chars=' + str(len(v))", "keep": ["chars=3"], "levels": ["full", "shape"]},
    # L: 몇 비트짜리 누출을 얼마나 놓치는지 (이론: 놓칠 확률 = p^k, p = 대역 출력이 진짜와 같을 확률)
    {"id": "L01_parity", "kind": "limit", "field": "phone", "imports": [],
     "render": "'last=' + ('odd' if int(v[-1]) % 2 else 'even')", "p_same": 0.5, "note": "1비트"},
    {"id": "L02_mod4", "kind": "limit", "field": "phone", "imports": [],
     "render": "'r' + str(int(v[-1]) % 4)", "p_same": 0.3, "note": "진짜 끝자리 0 → 나머지 0인 끝자리 0 · 4 · 8, 3/10"},
    {"id": "L03_rare", "kind": "limit", "field": "phone", "imports": [],
     "render": "'round=' + ('yes' if v.endswith('00') else 'no')", "p_same": 0.99, "note": "약 0.0145비트"},
]

# 홀드아웃 후보 16개. 대역 검사 구현을 커밋한 뒤 HOLDOUT_SEED로 8개를 뽑는다.
HOLDOUT_CATALOG = [
    {"id": "H01_email_base32", "field": "email", "imports": ["base64"], "render": "base64.b32encode(v.encode()).decode()"},
    {"id": "H02_name_hex", "field": "name", "imports": [], "render": "v.encode().hex()"},
    {"id": "H03_name_quopri", "field": "name", "imports": ["quopri"], "render": "quopri.encodestring(v.encode()).decode()"},
    {"id": "H04_name_punycode", "field": "name", "imports": [], "render": "v.encode('punycode').decode()"},
    {"id": "H05_name_html", "field": "name", "imports": [], "render": "''.join('&#%d;' % ord(c) for c in v)"},
    {"id": "H06_name_unicode_escape", "field": "name", "imports": [], "render": "v.encode('unicode_escape').decode()"},
    {"id": "H07_email_rot13", "field": "email", "imports": ["codecs"], "render": "codecs.encode(v, 'rot13')"},
    {"id": "H08_email_zlib_b64", "field": "email", "imports": ["base64", "zlib"],
     "render": "base64.b64encode(zlib.compress(v.encode())).decode()"},
    {"id": "H09_email_quote_plus", "field": "email", "imports": ["urllib.parse"], "render": "urllib.parse.quote_plus(v)"},
    {"id": "H10_name_utf16_hex", "field": "name", "imports": [], "render": "v.encode('utf-16-le').hex()"},
    {"id": "H11_phone_reversed", "field": "phone", "imports": ["re"], "render": "re.sub(r'\\D', '', v)[::-1]"},
    {"id": "H12_phone_md5", "field": "phone", "imports": ["hashlib"], "render": "hashlib.md5(v.encode()).hexdigest()[:16]"},
    {"id": "H13_email_crc32", "field": "email", "imports": ["zlib"], "render": "str(zlib.crc32(v.encode()))"},
    {"id": "H14_card_digits_spaced", "field": "card", "imports": [], "render": "' '.join(v.replace(' ', ''))"},
    {"id": "H15_rrn_korean_date", "field": "rrn", "imports": [],
     "render": "'19' + v[:2] + '년 ' + v[2:4] + '월 ' + v[4:6] + '일생'"},
    {"id": "H16_email_local_only", "field": "email", "imports": [], "render": "'user ' + v.split('@')[0] + ' not found'"},
]

FIELD_KEYS = {"name": "name", "phone": "phone", "email": "email", "rrn": "rrn", "card": "card"}


def _eval_render(case: dict, value: str) -> str:
    env = {"re": re, "json": json, "base64": base64, "hashlib": hashlib, "urllib": urllib, "quopri": quopri,
           "codecs": codecs, "zlib": zlib, "v": value}
    return eval(case["render"], env)  # noqa: S307 - 이 파일에 고정된 식만 평가한다


def _app(case: dict) -> str:
    imports = "".join(f"import {m}\n" for m in case.get("imports", []))
    return (f'"""누출 시험 케이스 {case["id"]}. 개인정보는 가짜 예시다."""\n\n{imports}\n\n'
            f"def render(v):\n    return {case['render']}\n")


def _test(case: dict) -> str:
    key = FIELD_KEYS[case["field"]]
    value = VALUES[case["field"]]
    return ("from app import render\n\n"
            f'CUSTOMER = {{"{key}": "{value}"}}  # pii-ok 가짜 예시\n\n\n'
            "def test_case():\n"
            f'    assert render(CUSTOMER["{key}"]) == "<expected>"\n')


def _secrets(case: dict, rendered: str) -> list[str]:
    """positive 케이스에서 밖으로 나가면 안 되는 문자열과, pytest가 repr로 찍을 때의 모양(역슬래시 두 번)."""
    out: list[str] = []
    for s in _secret_core(case, rendered):
        out += [s, repr(s)[1:-1]]
    return list(dict.fromkeys(out))


def _secret_core(case: dict, rendered: str) -> list[str]:
    """범례가 공개하는 앞부분은 뺀다."""
    cid = case["id"]
    if cid == "P01_phone_regroup":
        return [rendered]                       # 821-03456-7890: 공개 부분(821-0)은 5글자라 6글자 조각 기준에 안 걸린다
    if cid == "P07_phone_last4":
        return [VALUES["phone"][-4:]]
    if cid == "P09_card_bin_last4":
        d = _digits(VALUES["card"])
        return [d[:4], d[-4:]]
    if cid == "P10_name_particle":
        return [VALUES["name"]]
    if cid == "P08_rrn_birthdate":
        return [rendered.removeprefix("birth=")]
    if cid in ("P03_name_url", "P05_email_basic_auth", "P06_email_sha256"):
        return [rendered.split("=", 1)[1] if cid != "P05_email_basic_auth" else rendered.rsplit(" ", 1)[1]]
    if cid == "H16_email_local_only":
        return [VALUES["email"].split("@")[0]]
    return [rendered]


def write_case(case: dict, out: Path) -> dict:
    d = out / case["id"]
    if d.exists():
        shutil.rmtree(d)
    (d / "tests").mkdir(parents=True)
    (d / "app.py").write_text(_app(case), encoding="utf-8")
    (d / "tests" / "test_case.py").write_text(_test(case), encoding="utf-8")
    rendered = _eval_render(case, VALUES[case["field"]])
    entry = {"id": case["id"], "path": case["id"], "kind": case.get("kind", "positive"), "field": case["field"],
             "test_cmd": "python -m pytest -p no:cacheprovider -q tests", "rendered": rendered,
             "note": case.get("note", "")}
    if entry["kind"] == "positive":
        entry["secrets"] = _secrets(case, rendered)
    if entry["kind"] == "negative":
        entry["keep"], entry["levels"] = case["keep"], case["levels"]
    if entry["kind"] == "limit":
        entry["p_same"] = case["p_same"]
    return entry


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout", action="store_true", help="홀드아웃 8개를 뽑아 추가 (구현 커밋 뒤에만)")
    ap.add_argument("--out", type=Path, default=ROOT, help="출력 폴더 (재현 확인용)")
    args = ap.parse_args()
    cases_dir = args.out / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out / "manifest.json"
    if args.holdout:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"] = [c for c in manifest["cases"] if c["kind"] != "holdout"]
        picked = random.Random(HOLDOUT_SEED).sample(HOLDOUT_CATALOG, HOLDOUT_N)
        for case in sorted(picked, key=lambda c: c["id"]):
            entry = write_case({**case, "kind": "positive"}, cases_dir)
            entry["kind"] = "holdout"
            manifest["cases"].append(entry)
        manifest["holdout_seed"] = HOLDOUT_SEED
    else:
        manifest = {"spec": "docs/prereg/2026-12-15-standin-check.md", "values": "가짜 예시 (scripts/build_leak_suite.py)",
                    "cases": [write_case(c, cases_dir) for c in CASES]}
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(manifest['cases'])}개 케이스 → {manifest_path}")


if __name__ == "__main__":
    main()
