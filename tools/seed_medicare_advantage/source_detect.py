#!/usr/bin/env python3
"""Identify, and pick the newest version of, each Medicare Advantage source file.

The seeding workflow is "drop a new CSV into source_data/ and run go.py".  That
only works if the tooling can decide, without being told, which file plays
which role.  Filenames cannot be trusted for this -- CMS reissues files under
new names, and a human copying a download will rename it anything at all -- so
the role is determined by sniffing the CSV header row.

Roles and their discriminating header columns:

    ROLE_MONTHLY   "Contract Number" + "Plan ID" + "Organization Name"
                   The CMS Monthly Report By Plan public use file.
    ROLE_FHIR      "FHIR Provider Directory API URL"
                   Queryable FHIR Plan-Net API base URLs.
    ROLE_MPF       "MPF Provider Directory URL" (+ "Response Format")
                   Medicare Plan Finder provider directory files.

One more header is recognised specifically so it can be EXCLUDED:

    ROLE_DERIVED   "Plan Count"
                   payer_by_ma_contract.csv, which is generated output from
                   extract_payers.py rather than a source file.  Matching it
                   explicitly stops it being mistaken for a monthly report,
                   since it shares the "Contract Number" / "Organization Name"
                   columns.

Anything whose header matches no known role is reported as unknown rather than
guessed at, because silently ignoring a file the user just added would be the
most confusing possible failure.
"""

import csv
import os
import re

# The CMS exports come from a Windows toolchain and are not valid UTF-8: some
# plan names carry cp1252 punctuation (e.g. 0x96, an en dash).  Try UTF-8 with
# BOM tolerance first, then cp1252, which decodes every byte value and so
# cannot fail.  Mirrors open_source_csv() in seed.py and extract_payers.py.
SOURCE_ENCODINGS = ("utf-8-sig", "cp1252")

ROLE_MONTHLY = "monthly_report"
ROLE_FHIR = "fhir_api_urls"
ROLE_MPF = "mpf_urls"
ROLE_DERIVED = "derived_rollup"
ROLE_UNKNOWN = "unknown"

# Human readable labels used in console output.
ROLE_LABELS = {
    ROLE_MONTHLY: "CMS Monthly Report By Plan",
    ROLE_FHIR: "FHIR provider directory API URLs",
    ROLE_MPF: "MPF provider directory URLs",
    ROLE_DERIVED: "derived contract rollup (generated output, not a source)",
    ROLE_UNKNOWN: "unrecognised",
}

# The roles go.py must resolve before it can run the seed.
REQUIRED_ROLES = (ROLE_MONTHLY, ROLE_FHIR, ROLE_MPF)

# Matches a year/month stamp in a filename, e.g. Monthly_Report_By_Plan_2026_08.
# Accepts "_", "-" or "" between the year and the month.
_DATE_IN_NAME = re.compile(r"(20\d{2})[-_]?(0[1-9]|1[0-2])(?!\d)")


def read_header(*, path):
    """Return the CSV header row of *path* as a list of stripped strings.

    Returns an empty list when the file cannot be read or has no rows.
    """
    for encoding in SOURCE_ENCODINGS:
        try:
            with open(path, encoding=encoding, newline="") as handle:
                reader = csv.reader(handle)
                for row in reader:
                    return [column.strip().lstrip("\ufeff") for column in row]
                return []
        except UnicodeDecodeError:
            continue
        except OSError:
            return []
    return []


def classify_header(*, header):
    """Return the role implied by a CSV *header* row."""
    columns = {column.strip() for column in header}

    # Checked first: the derived rollup also carries "Contract Number" and
    # "Organization Name", so it must be excluded before the monthly test.
    if "Plan Count" in columns:
        return ROLE_DERIVED
    if "FHIR Provider Directory API URL" in columns:
        return ROLE_FHIR
    if "MPF Provider Directory URL" in columns:
        return ROLE_MPF
    if {"Contract Number", "Plan ID", "Organization Name"} <= columns:
        return ROLE_MONTHLY
    return ROLE_UNKNOWN


def version_key(*, path):
    """Return a sort key ranking candidate files by recency.

    A YYYY_MM stamp embedded in the filename is the strongest signal, because
    it describes the data's reporting period rather than when the file
    happened to be copied.  Files carrying one always outrank files that do
    not.  Modification time breaks ties and orders undated files.

    Returns (has_date, year, month, mtime, name) so plain tuple comparison
    does the right thing.
    """
    name = os.path.basename(path)
    match = _DATE_IN_NAME.search(name)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    if match:
        return (1, int(match.group(1)), int(match.group(2)), mtime, name)
    return (0, 0, 0, mtime, name)


def scan_source_dir(*, source_dir):
    """Classify every CSV in *source_dir*.

    Returns (by_role, unknown) where by_role maps a role to the list of
    candidate file paths sorted newest first, and unknown is a list of
    (path, header) pairs that matched no role.
    """
    by_role = {}
    unknown = []

    if not os.path.isdir(source_dir):
        return by_role, unknown

    for name in sorted(os.listdir(source_dir)):
        if not name.lower().endswith(".csv"):
            continue
        path = os.path.join(source_dir, name)
        if not os.path.isfile(path):
            continue

        header = read_header(path=path)
        role = classify_header(header=header) if header else ROLE_UNKNOWN

        if role == ROLE_UNKNOWN:
            unknown.append((path, header))
            continue

        by_role.setdefault(role, []).append(path)

    for role in by_role:
        by_role[role].sort(key=lambda p: version_key(path=p), reverse=True)

    return by_role, unknown


def select_latest(*, by_role):
    """Return {role: chosen_path} for the required roles present in *by_role*."""
    chosen = {}
    for role in REQUIRED_ROLES:
        candidates = by_role.get(role) or []
        if candidates:
            chosen[role] = candidates[0]
    return chosen


def missing_roles(*, chosen):
    """Return the required roles that *chosen* does not cover."""
    return [role for role in REQUIRED_ROLES if role not in chosen]
