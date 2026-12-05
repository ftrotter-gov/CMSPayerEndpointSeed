#!/usr/bin/env python3
"""Pre-flight checks run against new Medicare Advantage source data.

Every check here exists because seed.py would otherwise handle the situation
*silently*.  The seed is deliberately forgiving -- it drops rows it cannot
parse and keeps going -- which is the right behaviour for a batch job but the
wrong behaviour when a human has just dropped in a new file and wants to know
whether it is good.  These checks make the silent cases loud.

Severities:

    ERROR    go.py stops.  The data would be materially misread.
    WARNING  go.py continues but prints the detail.  Expected in normal runs
             (a handful of blank cells always exist in the CMS files).
"""

import csv
import os

from source_detect import SOURCE_ENCODINGS

ERROR = "ERROR"
WARNING = "WARNING"

# The only Response Format values seed.py knows how to map to an endpoint key.
# Anything else causes the URL to be dropped with no endpoint published.
KNOWN_RESPONSE_FORMATS = {"fhir json", "machine-readable json"}


class Finding:
    """One result from a pre-flight check."""

    def __init__(self, *, severity, check, message, detail=None):
        self.severity = severity
        self.check = check
        self.message = message
        self.detail = detail or []

    @property
    def is_error(self):
        return self.severity == ERROR

    def __repr__(self):
        return f"<Finding {self.severity} {self.check}: {self.message}>"


def read_rows(*, path):
    """Yield dict rows from a source CSV, honouring the cp1252 fallback."""
    for encoding in SOURCE_ENCODINGS:
        try:
            with open(path, encoding=encoding, newline="") as handle:
                return list(csv.DictReader(handle))
        except UnicodeDecodeError:
            continue
    raise SystemExit(
        f"ERROR: could not decode {path} as any of {', '.join(SOURCE_ENCODINGS)}"
    )


def check_contract_id_format(*, path, rows):
    """Every "Contract ID" cell must parse as "{CONTRACT_ID} - {PAYER NAME}".

    seed.parse_contract_id_field() splits on " - " and returns (None, None)
    when that fails; the caller then counts the row under
    skipped_no_contract_id and moves on.  A format change upstream would
    therefore silently discard the entire file.
    """
    findings = []
    bad = []
    blank = 0
    for index, row in enumerate(rows, start=2):  # row 1 is the header
        raw = (row.get("Contract ID") or "").strip()
        if not raw:
            blank += 1
            continue
        if " - " not in raw:
            bad.append(f"line {index}: {raw!r}")

    name = os.path.basename(path)
    if bad:
        findings.append(Finding(
            severity=ERROR,
            check="contract_id_format",
            message=(
                f"{name}: {len(bad)} row(s) whose 'Contract ID' is not in "
                f"'{{CONTRACT_ID}} - {{PAYER NAME}}' form. seed.py would "
                f"discard these rows silently."
            ),
            detail=bad[:10],
        ))
    if blank:
        findings.append(Finding(
            severity=WARNING,
            check="contract_id_format",
            message=f"{name}: {blank} row(s) with an empty 'Contract ID'.",
        ))
    return findings


def check_response_formats(*, path, rows):
    """The MPF file's "Response Format" column selects the endpoint key.

    An unrecognised value is counted under unknown_format and the URL is
    cleared, so the payer silently loses its endpoint.
    """
    findings = []
    counts = {}
    for row in rows:
        value = (row.get("Response Format") or "").strip()
        counts[value] = counts.get(value, 0) + 1

    name = os.path.basename(path)
    unknown = {
        value: count for value, count in counts.items()
        if value and value.lower() not in KNOWN_RESPONSE_FORMATS
    }
    if unknown:
        findings.append(Finding(
            severity=ERROR,
            check="response_format",
            message=(
                f"{name}: unrecognised 'Response Format' value(s). seed.py "
                f"maps only 'FHIR JSON' and 'Machine-readable JSON'; anything "
                f"else drops the URL and publishes no endpoint."
            ),
            detail=[
                f"{value!r}: {count} row(s)"
                for value, count in sorted(unknown.items())
            ],
        ))

    blank = counts.get("", 0)
    if blank:
        findings.append(Finding(
            severity=WARNING,
            check="response_format",
            message=f"{name}: {blank} row(s) with a blank 'Response Format'.",
        ))
    return findings


def check_single_contract_year(*, path, rows):
    """seed.py ignores "Contract Year" entirely.

    Because the loaders key on contract ID alone, a file spanning two contract
    years resolves to "whichever row happened to come last" for any contract
    present in both -- silently, and dependent on file ordering.
    """
    findings = []
    years = {}
    for row in rows:
        if "Contract Year" not in row:
            return findings
        value = (row.get("Contract Year") or "").strip()
        if value:
            years[value] = years.get(value, 0) + 1

    if len(years) > 1:
        findings.append(Finding(
            severity=ERROR,
            check="contract_year",
            message=(
                f"{os.path.basename(path)}: multiple 'Contract Year' values. "
                f"seed.py ignores this column and keys on contract ID alone, "
                f"so for any contract appearing in both years the last row "
                f"read wins, silently. Filter to a single year first."
            ),
            detail=[
                f"{year}: {count} row(s)" for year, count in sorted(years.items())
            ],
        ))
    return findings


def check_duplicate_contract_ids(*, path, rows, column="Contract ID"):
    """A contract appearing twice in one URL file means last-row-wins."""
    findings = []
    seen = {}
    for row in rows:
        raw = (row.get(column) or "").strip()
        if not raw:
            continue
        key = raw.split(" - ", 1)[0].strip() if " - " in raw else raw
        seen[key] = seen.get(key, 0) + 1

    duplicates = {key: count for key, count in seen.items() if count > 1}
    if duplicates:
        findings.append(Finding(
            severity=WARNING,
            check="duplicate_contract_ids",
            message=(
                f"{os.path.basename(path)}: {len(duplicates)} contract ID(s) "
                f"appear more than once. The last row read wins."
            ),
            detail=[
                f"{key}: {count}x"
                for key, count in sorted(duplicates.items())[:10]
            ],
        ))
    return findings


def curated_payer_dirs(*, output_base_dir):
    """Return the set of payer directory names holding curated (non-seed) files.

    Mirrors seed.directory_contains_curated_file(): a directory is curated if
    ANY well-known file in it has "is_seeded" set to anything other than
    exactly true.  Those directories are skipped wholesale by the seed.
    """
    import json

    curated = set()
    if not os.path.isdir(output_base_dir):
        return curated
    for dir_name in sorted(os.listdir(output_base_dir)):
        payer_dir = os.path.join(output_base_dir, dir_name)
        if not os.path.isdir(payer_dir):
            continue
        for file_name in sorted(os.listdir(payer_dir)):
            if not file_name.endswith(".well_known_payer.json"):
                continue
            try:
                with open(os.path.join(payer_dir, file_name), encoding="utf-8") as handle:
                    doc = json.load(handle)
            except (json.JSONDecodeError, OSError):
                curated.add(dir_name)
                break
            if doc.get("is_seeded", False) is not True:
                curated.add(dir_name)
                break
    return curated


def check_organization_name_drift(*, path, rows, output_base_dir, safe_name,
                                  normalize_legal_name):
    """Compare incoming Organization Names against what is already published.

    This is the highest consequence check in the suite.  The FPI is a hash of
    the normalized Organization Name, and the output directory name is derived
    from the same string, so renaming a payer upstream means:

      * a new FPI, and therefore a new filename
      * a new output directory, leaving the old one behind as an orphan
      * freshly minted f_plan_id values, because load_existing_f_plan_ids()
        looks in the NEW (empty) directory
      * and, worst of all, the curation guard stops protecting that payer,
        because the curated file is sitting in the OLD directory

    A drift affecting a curated payer is an ERROR.  A drift affecting a purely
    seeded payer is a WARNING, since reseeding it is harmless.
    """
    findings = []
    if not os.path.isdir(output_base_dir):
        return findings

    published_dirs = {
        name for name in os.listdir(output_base_dir)
        if os.path.isdir(os.path.join(output_base_dir, name))
    }
    if not published_dirs:
        return findings

    curated = curated_payer_dirs(output_base_dir=output_base_dir)

    # Directory names implied by the incoming data.
    incoming_dirs = set()
    for row in rows:
        org_name = (row.get("Organization Name") or "").strip()
        if org_name:
            incoming_dirs.add(safe_name(org_name))

    if not incoming_dirs:
        return findings

    vanished = sorted(published_dirs - incoming_dirs)
    curated_vanished = [name for name in vanished if name in curated]
    seeded_vanished = [name for name in vanished if name not in curated]

    if curated_vanished:
        findings.append(Finding(
            severity=ERROR,
            check="organization_name_drift",
            message=(
                f"{len(curated_vanished)} CURATED payer directory(ies) have no "
                f"matching Organization Name in the new data. If the payer was "
                f"renamed upstream, the seed will write a NEW directory under "
                f"the new name and the curated file will be silently orphaned "
                f"and left unprotected. Reconcile these by hand first."
            ),
            detail=curated_vanished,
        ))

    if seeded_vanished:
        findings.append(Finding(
            severity=WARNING,
            check="organization_name_drift",
            message=(
                f"{len(seeded_vanished)} seeded payer directory(ies) have no "
                f"matching Organization Name in the new data (ended contracts "
                f"or upstream renames). The seed never deletes, so these stay "
                f"on disk as orphans."
            ),
            detail=seeded_vanished[:15],
        ))

    return findings
