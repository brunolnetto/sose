"""#972: the machine-readable diagnostic issue codes are frozen and each has a diagnostic path.

``tests/support/diagnostic_issue_codes.py`` scans the modules that build issues for
their codes. Regenerate the committed list after a reviewed change with::

    python -c "from tests.support.diagnostic_issue_codes import write; write()"
"""

from __future__ import annotations

import pytest

from tests.support import diagnostic_issue_codes as codes


def test_committed_code_list_matches_the_codes_the_source_emits():
    committed = codes.SNAPSHOT_JSON.read_text(encoding="utf-8")
    fresh = codes.render(codes.scan())
    assert committed == fresh, (
        "diagnostic issue codes changed. Callers match on these codes: a removed or "
        "renamed code is breaking and needs a deprecation cycle (ADR-0011); a new code "
        "is compatible but needs a troubleshooting entry. After review, regenerate with "
        f"{codes.REGENERATE}\n{codes.diff(committed, fresh)}"
    )


def test_issue_types_are_only_built_by_the_scanned_emitters():
    unscanned = codes.issue_type_builders() - set(codes.EMITTERS)
    assert not unscanned, (
        f"{sorted(unscanned)} build {sorted(codes.ISSUE_TYPES)}; add them to "
        "EMITTERS in tests/support/diagnostic_issue_codes.py so their codes are frozen"
    )


def test_the_scan_finds_every_report_family():
    snapshot = codes.load()
    reports = {report for entry in snapshot["codes"] for report in entry["reports"]}
    assert reports == set(codes.EMITTERS.values())
    names = [entry["code"] for entry in snapshot["codes"]]
    assert len(names) == len(set(names))
    assert {"scheduled.command_missing", "job.config_drift",
            "storage.authoritative_not_process_durable"} <= set(names)


def test_every_code_has_a_troubleshooting_entry():
    index = codes.TROUBLESHOOTING_MD.read_text(encoding="utf-8")
    missing = [entry["code"] for entry in codes.load()["codes"]
               if f"| `{entry['code']}` |" not in index]
    assert not missing, f"docs/architecture/troubleshooting.md has no row for {missing}"


EMITTER = "sose/jobs/doctor.py"


def test_a_code_passed_as_a_variable_fails_the_scan():
    source = "def check(issues, name):\n    issues.append(JobDoctorIssue(name, 'm'))\n"
    with pytest.raises(codes.IssueCodeScanError, match=r"doctor.py:2: .*got name"):
        codes.scan_source(source, EMITTER)


def test_a_code_outside_the_pattern_fails_instead_of_being_skipped():
    assert codes.scan_source("JobDoctorIssue('job.v2_x', 'm')\n", EMITTER) == ["job.v2_x"]
    with pytest.raises(codes.IssueCodeScanError, match="got 'Job.Bad'"):
        codes.scan_source("JobDoctorIssue('Job.Bad', 'm')\n", EMITTER)
    with pytest.raises(codes.IssueCodeScanError, match="got 'nodot'"):
        codes.scan_source("StorageIssue(code='nodot', message='m')\n", EMITTER)


def test_wrapping_tuples_from_an_unscanned_source_fails_the_scan():
    source = "def collect(p):\n    return _wrap(other_tuple_issues(p))\n"
    with pytest.raises(codes.IssueCodeScanError, match="_wrap.*other_tuple_issues"):
        codes.scan_source(source, "sose/core/diagnostics.py")
