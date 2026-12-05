#!/usr/bin/env python3
"""Test suite for the go.py source detection and .env handling.

Covers tools/seed_medicare_advantage/source_detect.py and seed_env.py, which
together implement "drop a new CSV into source_data/ and run go.py".  The
behaviour that matters is that a file's ROLE comes from its header rather than
its name, that the newest file wins, and that generated output is never
mistaken for source data.

Run with either of:

    python3 tools/tests/test_source_detect.py
    python3 -m unittest discover -s tools/tests
"""

import os
import sys
import tempfile
import unittest

# Make the seeding tool directory importable regardless of where the tests run.
_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_TOOLS_DIR = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
_SEED_DIR = os.path.join(_TOOLS_DIR, "seed_medicare_advantage")
for _path in (_TOOLS_DIR, _SEED_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import seed_env  # noqa: E402
import source_detect  # noqa: E402

# Real header rows, copied from the CMS source files.
HEADER_MONTHLY = (
    '"Contract Number","Plan ID","Organization Type","Plan Type",'
    '"Offers Part D","Organization Name","Organization Marketing Name",'
    '"Plan Name","Parent Organization","Contract Effective Date","Enrollment"'
)
HEADER_FHIR = (
    '"Contract Year","Contract ID","FHIR Provider Directory API URL",'
    '"Last Entered Date","Last Entered By"'
)
HEADER_MPF = (
    '"Contract Year","Contract ID","MPF Provider Directory URL",'
    '"Response Format","Last Entered Date","Last Entered By"'
)
HEADER_DERIVED = (
    '"Contract Number","Plan Count","Organization Name",'
    '"Organization Marketing Name","Parent Organization"'
)


def write_csv(directory, name, header, rows=()):
    """Write a CSV with *header* into *directory* and return its path."""
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(header + "\r\n")
        for row in rows:
            handle.write(row + "\r\n")
    return path


def columns_of(header_line):
    return [column.strip('"') for column in header_line.split(",")]


class TestClassifyHeader(unittest.TestCase):
    """The role must come from the header, never from the filename."""

    def test_monthly_report(self):
        self.assertEqual(
            source_detect.classify_header(header=columns_of(HEADER_MONTHLY)),
            source_detect.ROLE_MONTHLY,
        )

    def test_fhir_api_urls(self):
        self.assertEqual(
            source_detect.classify_header(header=columns_of(HEADER_FHIR)),
            source_detect.ROLE_FHIR,
        )

    def test_mpf_urls(self):
        self.assertEqual(
            source_detect.classify_header(header=columns_of(HEADER_MPF)),
            source_detect.ROLE_MPF,
        )

    def test_derived_rollup_is_not_a_monthly_report(self):
        """payer_by_ma_contract.csv shares columns with the monthly report.

        It carries "Contract Number" and "Organization Name" too, so without
        the explicit "Plan Count" test it would be seeded as a census file.
        """
        self.assertEqual(
            source_detect.classify_header(header=columns_of(HEADER_DERIVED)),
            source_detect.ROLE_DERIVED,
        )

    def test_unknown_header(self):
        self.assertEqual(
            source_detect.classify_header(header=["Foo", "Bar"]),
            source_detect.ROLE_UNKNOWN,
        )


class TestScanSourceDir(unittest.TestCase):
    def test_roles_detected_regardless_of_filename(self):
        """Renaming the files must not change which role each one fills."""
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(tmp, "zzz_mystery.csv", HEADER_MONTHLY)
            write_csv(tmp, "aaa_something.csv", HEADER_FHIR)
            write_csv(tmp, "whatever.csv", HEADER_MPF)

            by_role, unknown = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)

            self.assertEqual(unknown, [])
            self.assertEqual(source_detect.missing_roles(chosen=chosen), [])
            self.assertTrue(
                chosen[source_detect.ROLE_MONTHLY].endswith("zzz_mystery.csv")
            )
            self.assertTrue(
                chosen[source_detect.ROLE_FHIR].endswith("aaa_something.csv")
            )
            self.assertTrue(
                chosen[source_detect.ROLE_MPF].endswith("whatever.csv")
            )

    def test_derived_rollup_excluded_from_required_roles(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(tmp, "payer_by_ma_contract.csv", HEADER_DERIVED)
            by_role, unknown = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)

            self.assertIn(source_detect.ROLE_DERIVED, by_role)
            self.assertNotIn(source_detect.ROLE_MONTHLY, chosen)
            self.assertEqual(unknown, [])

    def test_unknown_file_is_reported_not_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(tmp, "mystery.csv", '"Alpha","Beta"')
            by_role, unknown = source_detect.scan_source_dir(source_dir=tmp)

            self.assertEqual(by_role, {})
            self.assertEqual(len(unknown), 1)
            self.assertTrue(unknown[0][0].endswith("mystery.csv"))

    def test_missing_roles_are_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(tmp, "only_fhir.csv", HEADER_FHIR)
            by_role, _ = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)

            self.assertEqual(
                sorted(source_detect.missing_roles(chosen=chosen)),
                sorted([source_detect.ROLE_MONTHLY, source_detect.ROLE_MPF]),
            )

    def test_cp1252_file_is_still_classified(self):
        """The CMS monthly report is not valid UTF-8; detection must survive."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "legacy.csv")
            # Byte 0x96 is an en dash in cp1252 and is not valid UTF-8 on its
            # own, which is exactly the situation in the real CMS export.
            body = (
                HEADER_MONTHLY + "\r\n"
                + '"H1234","001","x","y","No","ACME \u2013 HEALTH",'
                  '"ACME","Plan","Parent","01/01/2020","5"'
            )
            with open(path, "wb") as handle:
                handle.write(body.encode("cp1252"))

            by_role, unknown = source_detect.scan_source_dir(source_dir=tmp)
            self.assertEqual(unknown, [])
            self.assertIn(source_detect.ROLE_MONTHLY, by_role)


class TestVersionSelection(unittest.TestCase):
    """The newest file wins, and a dated name beats an undated one."""

    def test_later_month_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(tmp, "Monthly_Report_By_Plan_2026_08.puf.csv", HEADER_MONTHLY)
            write_csv(tmp, "Monthly_Report_By_Plan_2026_11.puf.csv", HEADER_MONTHLY)

            by_role, _ = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)
            self.assertTrue(
                chosen[source_detect.ROLE_MONTHLY].endswith("2026_11.puf.csv")
            )

    def test_later_year_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(tmp, "report_2026_11.csv", HEADER_MONTHLY)
            write_csv(tmp, "report_2027_01.csv", HEADER_MONTHLY)

            by_role, _ = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)
            self.assertTrue(
                chosen[source_detect.ROLE_MONTHLY].endswith("2027_01.csv")
            )

    def test_dated_name_beats_undated_even_when_older(self):
        """A YYYY_MM stamp describes the data period, so it outranks mtime."""
        with tempfile.TemporaryDirectory() as tmp:
            dated = write_csv(tmp, "report_2026_01.csv", HEADER_MONTHLY)
            undated = write_csv(tmp, "report_latest.csv", HEADER_MONTHLY)
            # Make the undated file clearly newer on disk.
            os.utime(dated, (1_000_000, 1_000_000))
            os.utime(undated, (2_000_000, 2_000_000))

            by_role, _ = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)
            self.assertEqual(chosen[source_detect.ROLE_MONTHLY], dated)

    def test_mtime_breaks_ties_between_undated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            older = write_csv(tmp, "a_urls.csv", HEADER_MPF)
            newer = write_csv(tmp, "b_urls.csv", HEADER_MPF)
            os.utime(older, (1_000_000, 1_000_000))
            os.utime(newer, (2_000_000, 2_000_000))

            by_role, _ = source_detect.scan_source_dir(source_dir=tmp)
            chosen = source_detect.select_latest(by_role=by_role)
            self.assertEqual(chosen[source_detect.ROLE_MPF], newer)


class TestEnvFile(unittest.TestCase):
    """.env parsing, writing, and the documented precedence order."""

    def test_parse_basic(self):
        parsed = seed_env.parse_env_text(text="A=1\nB=two\n")
        self.assertEqual(parsed, {"A": "1", "B": "two"})

    def test_parse_ignores_comments_and_blanks(self):
        parsed = seed_env.parse_env_text(
            text="# a comment\n\nA=1\n   \n# another\nB=2\n"
        )
        self.assertEqual(parsed, {"A": "1", "B": "2"})

    def test_parse_strips_quotes(self):
        parsed = seed_env.parse_env_text(text="A='one'\nB=\"two\"\n")
        self.assertEqual(parsed, {"A": "one", "B": "two"})

    def test_parse_ignores_malformed_lines(self):
        """A stray note in the file must not break a seeding run."""
        parsed = seed_env.parse_env_text(text="A=1\nthis is not a setting\nB=2\n")
        self.assertEqual(parsed, {"A": "1", "B": "2"})

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            seed_env.write_env_file(
                values={
                    seed_env.VAR_MONTHLY_REPORT: "source_data/m.csv",
                    seed_env.VAR_FHIR_API_URLS: "source_data/f.csv",
                    seed_env.VAR_MPF_URLS: "source_data/p.csv",
                },
                env_path=env_path,
            )
            loaded = seed_env.load_env_file(env_path=env_path)
            self.assertEqual(loaded[seed_env.VAR_MONTHLY_REPORT], "source_data/m.csv")
            self.assertEqual(loaded[seed_env.VAR_FHIR_API_URLS], "source_data/f.csv")
            self.assertEqual(loaded[seed_env.VAR_MPF_URLS], "source_data/p.csv")

    def test_relative_paths_anchor_to_env_dir_not_cwd(self):
        """Running from any directory must resolve to the same file."""
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            seed_env.write_env_file(
                values={seed_env.VAR_MONTHLY_REPORT: "source_data/m.csv"},
                env_path=env_path,
            )
            resolved = seed_env.resolve_path(
                name=seed_env.VAR_MONTHLY_REPORT, env_path=env_path
            )
            self.assertEqual(
                resolved, os.path.join(tmp, "source_data", "m.csv")
            )

    def test_override_beats_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            seed_env.write_env_file(
                values={seed_env.VAR_MONTHLY_REPORT: "from_env_file.csv"},
                env_path=env_path,
            )
            resolved = seed_env.resolve_path(
                name=seed_env.VAR_MONTHLY_REPORT,
                override="/explicit/flag.csv",
                env_path=env_path,
            )
            self.assertEqual(resolved, "/explicit/flag.csv")

    def test_environment_variable_beats_env_file(self):
        """Matches the FPI_REFERENCE_DATA_DIR precedent."""
        name = "TEST_SEED_PRECEDENCE_VAR"
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            with open(env_path, "w", encoding="utf-8") as handle:
                handle.write(f"{name}=from_file.csv\n")

            os.environ[name] = "from_environ.csv"
            try:
                resolved = seed_env.resolve_path(name=name, env_path=env_path)
            finally:
                del os.environ[name]

            self.assertEqual(resolved, os.path.join(tmp, "from_environ.csv"))

    def test_default_used_when_nothing_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            resolved = seed_env.resolve_path(
                name="TEST_SEED_ABSENT_VAR",
                default="source_data/fallback.csv",
                env_path=env_path,
            )
            self.assertEqual(
                resolved, os.path.join(tmp, "source_data", "fallback.csv")
            )

    def test_to_env_value_keeps_internal_paths_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            inside = os.path.join(tmp, "source_data", "m.csv")
            self.assertEqual(
                seed_env.to_env_value(path=inside, env_path=env_path),
                os.path.join("source_data", "m.csv"),
            )


if __name__ == "__main__":
    unittest.main()
