"""Rebuild reviewed slices from pinned GitHub files. Never import or execute upstream code."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "benchmarks" / "repair" / "kvalue_v3"
TEST_CMD = "python -m pytest -p no:cacheprovider -q tests"
TARGET = "subject.py"
TEST = "tests/test_cases.py"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_sources() -> list[dict]:
    return json.loads((SUITE / "sources.json").read_text(encoding="utf-8"))["candidates"]


def read_file(repo: str, rev: str, path: str, sha: str, cache: Path | None) -> str:
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(r"[0-9a-f]{40}", rev):
        raise ValueError("Invalid repository or commit")
    if not re.fullmatch(r"[\w./-]+", path) or ".." in path or path.startswith("/"):
        raise ValueError("Invalid upstream path")
    if cache:
        data = (cache / rev / path).read_bytes()
    else:
        url = f"https://raw.githubusercontent.com/{repo}/{rev}/{path}"
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read(4_000_000)
    if digest(data) != sha:
        raise ValueError(f"SHA-256 mismatch: {repo}@{rev}/{path}")
    return data.decode("utf-8").replace("\r\n", "\n")


def extract(bid: str, files: dict[str, str], fixed: bool) -> str:
    """Ranges are inclusive and 1-based. Only adapter code lives outside the ranges."""
    def lines(path: str, start: int, end: int) -> str:
        return "\n".join(line.rstrip() for line in files[path].splitlines()[start - 1:end])

    if bid == "pydantic_luhn_carry":
        method = lines("pydantic/types.py", 642, 660 if fixed else 658)
        return f"""class errors:
    class LuhnValidationError(ValueError):
        pass


class PaymentCardNumber(str):
{method}
"""
    if bid == "pydantic_name_email_quote":
        path = "pydantic/networks.py"
        return f"""class NameEmail:
{lines(path, 458, 462)}

{lines(path, 504, 508 if fixed else 505)}
"""
    constants = "email_validator/rfc_constants.py"
    if bid == "email_role_typo":
        path = "email_validator/validate_email.py"
        return f"""from types import SimpleNamespace

{lines(constants, 47, 52)}


def normalize(address):
    local, domain = address.rsplit("@", 1)
    ret = SimpleNamespace(local_part=local, ascii_local_part=local, domain=domain)
{lines(path, 85, 92)}
{lines(path, 117, 117)}
    return ret.normalized
"""
    if bid == "email_domain_length":
        path = "email_validator/syntax.py"
        return f"""from types import SimpleNamespace

{lines(constants, 42, 45)}


class EmailSyntaxError(ValueError):
    pass


{lines(path, 42, 47)}


{lines(path, 467, 505)}


def check(address):
    ascii_domain = address.rsplit("@", 1)[1]
{lines(path, 394, 403)}
    validate_email_length(SimpleNamespace(ascii_email=address, normalized=address))
"""
    if bid == "mastercard_bin_overmatch":
        path = "src/validators/card.py"
        return f"""import re


{lines(path, 11, 11)}
{lines(path, 32, 40)}


{lines(path, 66, 66)}
{lines(path, 83, 84)}
"""
    if bid == "email_local_64_octets":
        path = "validators/email.py"
        return f"""import re

{lines(path, 5, 22)}


{lines(path, 26, 26)}
{lines(path, 54, 75 if fixed else 72)}
"""
    if bid == "domain_label_63":
        return f"""import re
from ipaddress import ip_address

force_text = str


def _(text):
    return text


class ValidationError(ValueError):
    def __init__(self, message, code=None):
        super().__init__(message)


def validate_ipv46_address(value):
    try:
        ip_address(value)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


{lines("django/core/validators.py", 137, 196 if fixed else 197)}
"""
    raise ValueError(f"Missing recipe: {bid}")


def test_source(record: dict) -> str:
    sections = ["import pytest\n\nimport subject" if any(
        "pytest." in c["check"] for c in record["cases"]
    ) else "import subject"]
    for i, case in enumerate(record["cases"], 1):
        body = case["check"].replace("\n", "\n    ")
        sections.append(f"def test_case_{i}():\n    value = {case['input']!r}\n    {body}")
    return "\n\n\n".join(sections) + "\n"


def materialize(record: dict, cache: Path | None) -> dict[str, str]:
    bid = record["bug_id"]
    generated = {f"{bid}/{TEST}": test_source(record)}
    for version in ("buggy", "fixed"):
        files = {
            path: read_file(record["repository"], record[f"{version}_commit"], path, sha, cache)
            for path, sha in record["upstream_sha256"][version].items()
        }
        fixed = version == "fixed"
        location = f"_oracle/{bid}.py" if fixed else f"{bid}/{TARGET}"
        generated[location] = extract(bid, files, fixed)
        notice = files[record["license_path"]]
        if fixed and notice != generated[f"{bid}/LICENSE"]:
            raise ValueError(f"License changed: {bid}")
        generated[f"{bid}/LICENSE"] = notice
        if fixed and record["upstream_test"]:
            test = files[record["upstream_test"]]
            if not all(anchor in test for anchor in record["test_evidence"]):
                raise ValueError(f"Missing upstream regression evidence: {bid}")
    for extra in record.get("additional_notices", []):
        notice = read_file(
            extra["repository"], extra["commit"], extra["path"], extra["sha256"], cache
        )
        generated[f"{bid}/{extra['name']}"] = notice.rstrip("\n") + "\n"
    return generated


def manifest_entry(record: dict, files: dict[str, str]) -> dict:
    bid = record["bug_id"]
    return {
        "id": f"kvalue_v3/{bid}", "path": bid, "target": TARGET,
        "oracle": f"_oracle/{bid}.py", "test_cmd": TEST_CMD,
        "sha256": {path: digest(data.encode()) for path, data in sorted(files.items())},
    }


def build(cache: Path | None) -> dict[str, str]:
    generated = {}
    bugs = []
    for record in load_sources():
        if record["decision"] != "selected":
            continue
        bid = record["bug_id"]
        if not re.fullmatch(r"[a-z][a-z0-9_]+", bid) or f"{bid}/{TEST}" in generated:
            raise ValueError(f"Invalid or duplicate id: {bid}")
        files = materialize(record, cache)
        bugs.append(manifest_entry(record, files))
        generated.update(files)
    manifest = {"source": "External fixes and test provenance in sources.json",
                "license": "Per case LICENSE and additional notices, including _oracle", "bugs": bugs}
    generated["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    return generated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Offline cache: <SHA>/<upstream path>")
    parser.add_argument("--out", type=Path, default=SUITE)
    parser.add_argument("--check", action="store_true", help="Compare without writing")
    args = parser.parse_args()
    files = build(args.source)
    for rel, data in files.items():
        path = args.out / rel
        if not path.resolve().is_relative_to(args.out.resolve()):
            raise ValueError(f"Unsafe output: {rel}")
        if args.check:
            if path.read_text(encoding="utf-8") != data:
                raise ValueError(f"Rebuild differs: {rel}")
        else:
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(data, encoding="utf-8", newline="\n")
    print(f"{'Checked' if args.check else 'Built'} {len(files)} files in {args.out}")


if __name__ == "__main__":
    main()
