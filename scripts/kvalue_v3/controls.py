"""Diagnostic patches. These are deliberately wrong, not new benchmark bugs."""

from __future__ import annotations

from build_kvalue_v3 import SUITE, TARGET
from eval_repair import oracle_response
from validate_kvalue_v3 import check_files, require

from .hidden import grade
from .runner import catalog, evaluate

NAME = "pydantic_name_email_quote"
EDITS = {
    "pydantic_luhn_carry": ("digit > 9", "digit == 10"),
    "email_role_typo": (
        "ret.ascii_local_part.lower() in CASE_INSENSITIVE_MAILBOX_NAMES",
        "(ret.ascii_local_part == 'Marketing' or ret.ascii_local_part.lower() "
        "in set(CASE_INSENSITIVE_MAILBOX_NAMES) - {'marketing'})",
    ),
    "email_domain_length": ("len(ascii_domain) > DOMAIN_MAX_LENGTH",
                            "len(ascii_domain) == DOMAIN_MAX_LENGTH + 1"),
    NAME: ("'@' in self.name", "self.name == self.email"),
    "mastercard_bin_overmatch": ("|2720)", "|272[01])"),
    "email_local_64_octets": ('len(user_part.encode("utf-8"))', "len(user_part)"),
    "domain_label_63": ("[A-Z0-9-]{2,63}", "[A-Z0-9-]{2,}"),
}


class Control:
    """Prewritten response with no request history or network access."""

    def __init__(self, original, patch):
        self.response = oracle_response(original, patch, TARGET)

    def complete(self, messages, **kwargs):
        return self.response


def verify(sandbox, runner):
    report = {"kind": "verification", "runner": runner, "bugs": {}, "controls": {}, "errors": []}
    for bid, (record, bug) in catalog().items():
        files = check_files(SUITE, bug, record)
        oracle = files[bug["oracle"]]
        before, after = EDITS[bid]
        require(oracle.count(before) == 1, "Invalid negative control")
        try:
            result = grade(bid, oracle, sandbox)
            report["bugs"][bid] = result
            if result["failed"]:
                report["errors"].append(bid + "/oracle_failed")
        except Exception:
            report["errors"].append(bid + "/oracle_infra")
        client = Control(files[f"{bid}/{TARGET}"], oracle.replace(before, after))
        job = {"bug_id": bid, "condition": "C2", "repetition": 1, "max_attempts": 3}
        row, hidden = evaluate(job, sandbox, client)
        report["controls"][bid] = {
            "public_passed": len(record["cases"]) if row["final_success"] else None,
            "hidden_failed": hidden["failed"] if hidden else None,
            "hidden_passed": hidden["passed"] if hidden else None,
            "repair_attempts": row["repair_attempts"],
            "public_pass_hidden_fail": row["public_pass_hidden_fail"],
        }
        if not row["first_attempt_success"] or hidden is None:
            report["errors"].append(bid + "/control_invalid")
        elif not row["public_pass_hidden_fail"]:
            report["errors"].append(bid + "/control_undetected")
    report["negative_control"] = report["controls"][NAME]
    return report
