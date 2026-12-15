"""Offline integrity tests. These never execute downloaded code or contact a model."""

import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from secure_autofix.agent.patcher import apply_edits, parse_response
from secure_autofix.agent.verify import TestReport
from secure_autofix.masking import Masker, TokenVault
from secure_autofix.masking.varstyle import VarStyle

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_kvalue_v3 as build  # noqa: E402
import eval_repair  # noqa: E402
import validate_kvalue_v3 as validate  # noqa: E402

RECORDS = build.load_sources()
BUGS = json.loads((build.SUITE / "manifest.json").read_text(encoding="utf-8"))["bugs"]
PILOT = validate.verify_index(RECORDS, BUGS)


def test_frozen_candidates_and_provenance():
    assert len(RECORDS) == 25
    assert [r["fixed_commit"][:7] for r in PILOT] == [
        "4f8f939", "b0f6661", "8d2610a", "deeb110", "a55c62d", "40cac07", "2400329",
    ]
    for record in RECORDS:
        assert record["license"] and record["license_url"] and record["test_origin"]
        assert record["bug_type"] and isinstance(record["overlap_families"], list)
        if record["decision"] != "selected":
            assert record["reproduction_status"] == record["masking_status"] == "not_run"
            continue
        assert record["reproduction_status"] == "buggy_fail_fixed_pass"
        assert record["masking_status"] == "full_input_detected"
        for version in ("buggy", "fixed"):
            hashes = record["upstream_sha256"][version]
            assert record["license_path"] in hashes
            assert all(len(bytes.fromhex(h)) == 32 for h in hashes.values())
        if record["upstream_test"]:
            assert record["upstream_test"] in hashes
            assert record["test_evidence"]
        else:
            assert all(c["origin"] == "team" for c in record["cases"])


def test_reject_duplicate_and_extra_manifest_entries():
    with pytest.raises(ValueError, match="Invalid id"):
        validate.verify_index([*RECORDS, RECORDS[0]], BUGS)
    with pytest.raises(ValueError, match="Duplicate commit"):
        validate.verify_index([*RECORDS, dict(RECORDS[0], bug_id="copy")], BUGS)
    with pytest.raises(ValueError, match="Manifest"):
        validate.verify_index(RECORDS, BUGS + BUGS[:1])


@pytest.mark.parametrize("index", range(len(BUGS)), ids=[b["path"] for b in BUGS])
def test_oracle_patch_and_annotated_inputs(index, tmp_path):
    record, bug = PILOT[index], BUGS[index]
    data = validate.check_files(build.SUITE, bug, record)
    path = bug["path"]
    source = data[f"{path}/{build.TARGET}"]
    tests = data[f"{path}/{build.TEST}"]
    oracle = data[bug["oracle"]]
    for text in (source, tests, oracle):
        compile(text, "<fixture>", "exec")
    assert oracle != source and "_oracle" not in tests
    assert data[f"{path}/LICENSE"].strip()
    for item in record.get("additional_notices", []):
        assert data[f"{path}/{item['name']}"].strip() and item["license"]
    audit = validate.audit(record, source + "\n" + tests)
    assert audit["fn"] == 0 and audit["tp"] == record["masking_counts"]["tp"]
    # Permit removing a known false positive, but never adding one.
    assert audit["fp"] <= record["masking_counts"]["fp"]
    for case in record["cases"]:
        if not case["regression"]:
            continue
        vault = TokenVault()
        literal = repr(case["input"])
        token = Masker().mask(literal, vault).text
        style = VarStyle()
        name = style.to_vars(token, token)
        assert name.startswith(record["sensitive_data_type"] + "_")
        assert Masker.unmask(style.from_vars(name), vault) == (literal, [])
    response = eval_repair.oracle_response(source, oracle, bug["target"])
    (tmp_path / build.TARGET).write_text(source, encoding="utf-8")
    edits = parse_response(response).edits
    applied = apply_edits(tmp_path, edits)
    assert set(applied) == {build.TARGET}
    assert applied[build.TARGET][1].rstrip("\n") == oracle.rstrip("\n")


def test_changed_snapshot_or_command_is_rejected(tmp_path):
    bug = BUGS[0]
    path = bug["path"]
    shutil.copytree(build.SUITE / path, tmp_path / path)
    (tmp_path / "_oracle").mkdir()
    shutil.copyfile(build.SUITE / bug["oracle"], tmp_path / bug["oracle"])
    with pytest.raises(ValueError, match="checksum"):
        validate.check_files(tmp_path, dict(bug, test_cmd="other"), PILOT[0])
    (tmp_path / path / build.TEST).write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        validate.check_files(tmp_path, bug, PILOT[0])


def test_untrusted_source_is_not_used(tmp_path):
    rev = PILOT[0]["buggy_commit"]
    (tmp_path / rev).mkdir()
    (tmp_path / rev / "code.py").write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="SHA-256"):
        build.read_file(PILOT[0]["repository"], rev, "code.py", "0" * 64, tmp_path)


def test_unrelated_hits_cannot_qualify_a_trigger():
    row = deepcopy(PILOT[0])
    row["cases"][0]["input"] = "undetected"
    row["cases"][0]["labels"] = ["undetected"]
    with pytest.raises(ValueError, match="not fully masked"):
        validate.audit(row, "undetected\n" + row["cases"][1]["input"])


@pytest.mark.parametrize("bad", ["passed", "skipped", "error", "missing"])
def test_require_real_failures_and_identical_ids(bad):
    cases = [{"regression": True}, {"regression": False}]
    first, second = (f"tests.test_cases::test_case_{i}" for i in (1, 2))
    before = TestReport(results={first: "failed", second: "passed"})
    after = TestReport(results={first: "passed", second: "passed"})
    validate.check_reports(cases, before, after)
    if bad == "missing":
        del after.results[second]
    else:
        before.results[first] = bad
    with pytest.raises(ValueError):
        validate.check_reports(cases, before, after)


def test_report_is_complete_and_separate_from_model_results():
    # Bind the archived run to these inputs, tests and patches even after a rebuild.
    manifest = (build.SUITE / "manifest.json").read_text(encoding="utf-8")
    assert build.digest(manifest.encode()) == (
        "b989fed489b464f4abdb2b2628e5675b477f522785e47b0dccb7b0d9a8c10d4e"
    )
    report = json.loads((ROOT / PILOT[0]["evidence"]).read_text(encoding="utf-8"))
    assert report["kind"] == "oracle" and report["errors"] == []
    assert set(report["bugs"]) == {b["path"] for b in BUGS}
    for record in PILOT:
        row = report["bugs"][record["bug_id"]]
        assert row["masking"] == record["masking_counts"]
        for condition in validate.MODES:
            run = row[condition]
            assert run["status"] == "fixed" and run["verification"] == "structured"
            assert run["leftover"] == run["unknown"] == 0
            assert run["raw_values"] == (len(validate.labels(record)) if condition == "C0" else 0)
            assert run["shape"] == (condition == "C6")
            assert run["variables"] == (condition == "C2v")
            validate.check_reports(record["cases"], TestReport(results=run["before"]),
                                   TestReport(results=run["after"]))
