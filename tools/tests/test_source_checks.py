#!/usr/bin/env python3
"""Test suite for tools/seed_medicare_advantage/source_checks.py.

Each check exists to make one of seed.py's SILENT fallbacks loud, so these
tests assert that the loud behaviour actually triggers.

Run with either of:

    python3 tools/tests/test_source_checks.py
    python3 -m unittest discover -s tools/tests
"""

import json
import os
import re
import sys
import tempfile
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_TOOLS_DIR = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
_SEED_DIR = os.path.join(_TOOLS_DIR, "seed_medicare_advantage")
for _path in (_TOOLS_DIR, _SEED_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import source_checks  # noqa: E402


def severities(findings):
    return [f.severity for f in findings]


class TestContractIdFormat(unittest.TestCase):
    """seed.parse_contract_id_field() discards anything without ' - '."""

    def test_valid_rows_pass(self):
        rows = [{"Contract ID": "H0028 - CHA HMO, INC."},
                {"Contract ID": "H1234 - ACME HEALTH"}]
        findings = source_checks.check_contract_id_format(path="f.csv", rows=rows)
        self.assertEqual(findings, [])

    def test_missing_separator_is_an_error(self):
        rows = [{"Contract ID": "H0028"}]
        findings = source_checks.check_contract_id_format(path="f.csv", rows=rows)
        self.assertIn(source_checks.ERROR, severities(findings))

    def test_blank_is_only_a_warning(self):
        rows = [{"Contract ID": ""}]
        findings = source_checks.check_contract_id_format(path="f.csv", rows=rows)
        self.assertEqual(severities(findings), [source_checks.WARNING])


class TestResponseFormats(unittest.TestCase):
    """An unmapped Response Format silently drops the payer's endpoint."""

    def test_known_formats_pass(self):
        rows = [{"Response Format": "FHIR JSON"},
                {"Response Format": "Machine-readable JSON"}]
        findings = source_checks.check_response_formats(path="f.csv", rows=rows)
        self.assertEqual(findings, [])

    def test_case_insensitive(self):
        rows = [{"Response Format": "fhir json"}]
        findings = source_checks.check_response_formats(path="f.csv", rows=rows)
        self.assertEqual(findings, [])

    def test_unknown_format_is_an_error(self):
        rows = [{"Response Format": "NDH JSON"}]
        findings = source_checks.check_response_formats(path="f.csv", rows=rows)
        self.assertIn(source_checks.ERROR, severities(findings))

    def test_blank_format_is_only_a_warning(self):
        rows = [{"Response Format": ""}]
        findings = source_checks.check_response_formats(path="f.csv", rows=rows)
        self.assertEqual(severities(findings), [source_checks.WARNING])


class TestContractYear(unittest.TestCase):
    """seed.py ignores Contract Year, so mixed years mean last-row-wins."""

    def test_single_year_passes(self):
        rows = [{"Contract Year": "2027"}, {"Contract Year": "2027"}]
        findings = source_checks.check_single_contract_year(path="f.csv", rows=rows)
        self.assertEqual(findings, [])

    def test_mixed_years_is_an_error(self):
        rows = [{"Contract Year": "2026"}, {"Contract Year": "2027"}]
        findings = source_checks.check_single_contract_year(path="f.csv", rows=rows)
        self.assertIn(source_checks.ERROR, severities(findings))

    def test_absent_column_is_skipped(self):
        rows = [{"Contract Number": "H1234"}]
        findings = source_checks.check_single_contract_year(path="f.csv", rows=rows)
        self.assertEqual(findings, [])


class TestDuplicateContractIds(unittest.TestCase):
    def test_unique_ids_pass(self):
        rows = [{"Contract ID": "H1 - A"}, {"Contract ID": "H2 - B"}]
        findings = source_checks.check_duplicate_contract_ids(path="f.csv", rows=rows)
        self.assertEqual(findings, [])

    def test_duplicate_id_warns(self):
        rows = [{"Contract ID": "H1 - A"}, {"Contract ID": "H1 - A"}]
        findings = source_checks.check_duplicate_contract_ids(path="f.csv", rows=rows)
        self.assertEqual(severities(findings), [source_checks.WARNING])


def write_payer(base, dir_name, file_name, is_seeded):
    """Create a minimal well-known payer file for the guard tests."""
    payer_dir = os.path.join(base, dir_name)
    os.makedirs(payer_dir, exist_ok=True)
    path = os.path.join(payer_dir, file_name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"is_seeded": is_seeded, "identifier": []}, handle)
    return path


def fake_safe_name(name):
    """Minimal stand in for seed.safe_name()."""
    name = name.lower().replace(" ", "_")
    name = re.sub(r"[^a-z0-9_]", "", name)
    return re.sub(r"_+", "_", name).strip("_")


class TestCuratedPayerDirs(unittest.TestCase):
    def test_detects_curated_and_ignores_seeded(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_payer(tmp, "seeded_payer", "a.well_known_payer.json", True)
            write_payer(tmp, "curated_payer", "b.well_known_payer.json", False)

            curated = source_checks.curated_payer_dirs(output_base_dir=tmp)
            self.assertEqual(curated, {"curated_payer"})

    def test_directory_is_curated_if_any_file_is(self):
        """Mirrors seed.directory_contains_curated_file()."""
        with tempfile.TemporaryDirectory() as tmp:
            write_payer(tmp, "mixed", "seed.well_known_payer.json", True)
            write_payer(tmp, "mixed", "curated.well_known_payer.json", False)

            curated = source_checks.curated_payer_dirs(output_base_dir=tmp)
            self.assertEqual(curated, {"mixed"})

    def test_unreadable_file_is_treated_as_curated(self):
        with tempfile.TemporaryDirectory() as tmp:
            payer_dir = os.path.join(tmp, "broken")
            os.makedirs(payer_dir)
            broken = os.path.join(payer_dir, "x.well_known_payer.json")
            with open(broken, "w", encoding="utf-8") as handle:
                handle.write("{ not json")

            curated = source_checks.curated_payer_dirs(output_base_dir=tmp)
            self.assertEqual(curated, {"broken"})


class TestOrganizationNameDrift(unittest.TestCase):
    """The highest consequence check: a rename orphans curated data."""

    def test_no_drift_when_names_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_payer(tmp, "acme_health", "a.well_known_payer.json", True)
            rows = [{"Organization Name": "ACME HEALTH"}]

            findings = source_checks.check_organization_name_drift(
                path="m.csv", rows=rows, output_base_dir=tmp,
                safe_name=fake_safe_name, normalize_legal_name=None,
            )
            self.assertEqual(findings, [])

    def test_curated_payer_disappearing_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_payer(tmp, "curated_co", "a.well_known_payer.json", False)
            rows = [{"Organization Name": "SOMETHING ELSE"}]

            findings = source_checks.check_organization_name_drift(
                path="m.csv", rows=rows, output_base_dir=tmp,
                safe_name=fake_safe_name, normalize_legal_name=None,
            )
            errors = [f for f in findings if f.is_error]
            self.assertEqual(len(errors), 1)
            self.assertIn("curated_co", errors[0].detail)

    def test_seeded_payer_disappearing_is_only_a_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_payer(tmp, "ended_co", "a.well_known_payer.json", True)
            rows = [{"Organization Name": "SOMETHING ELSE"}]

            findings = source_checks.check_organization_name_drift(
                path="m.csv", rows=rows, output_base_dir=tmp,
                safe_name=fake_safe_name, normalize_legal_name=None,
            )
            self.assertTrue(findings)
            self.assertEqual(severities(findings), [source_checks.WARNING])


if __name__ == "__main__":
    unittest.main()
