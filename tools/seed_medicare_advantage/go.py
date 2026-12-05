#!/usr/bin/env python3
"""One command to reseed Medicare Advantage payer data from new source files.

    python3 tools/seed_medicare_advantage/go.py

Drop new CSVs into source_data/ and run this from anywhere.  It will:

    1. scan source_data/ and work out which file plays which role, by reading
       each CSV's header rather than trusting its filename
    2. pick the newest file for each role, preferring a YYYY_MM stamp in the
       filename over modification time
    3. write those choices to .env, so seed.py and any later run agree
    4. run pre-flight checks that turn seed.py's silent fallbacks into loud
       failures
    5. run the test suite, regenerate the contract rollup, run the seed, and
       regenerate the reports
    6. verify that no curated file was touched, and print a git diffstat

Everything is anchored to this file's own location, so the working directory
never matters.  Pass --source-dir to read source files from somewhere else;
output still goes to the repository that contains this script.
"""

import argparse
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
TESTS_DIR = os.path.join(TOOLS_DIR, "tests")
DEFAULT_SOURCE_DIR = os.path.join(SCRIPT_DIR, "source_data")
OUTPUT_BASE_DIR = os.path.join(REPO_ROOT, "payer_index_files", "medicare_advantage")
REPORTS_DIR = os.path.join(REPO_ROOT, "reports")

# The derived contract rollup is generated output, so it is written to
# reports/ rather than back into source_data/, which holds source data only.
ROLLUP_PATH = os.path.join(REPORTS_DIR, "payer_by_ma_contract.csv")

for _path in (SCRIPT_DIR, TOOLS_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import seed_env  # noqa: E402
import source_checks  # noqa: E402
import source_detect  # noqa: E402

RULE = "=" * 72


def heading(text):
    print()
    print(RULE)
    print(text)
    print(RULE)


def run_step(*, label, argv, cwd=REPO_ROOT):
    """Run a subprocess step, streaming its output. Returns True on success."""
    print()
    print(f"--- {label} ---")
    print(f"$ {' '.join(argv)}")
    print()
    result = subprocess.run(argv, cwd=cwd)
    if result.returncode != 0:
        print(f"\n!! {label} failed with exit code {result.returncode}")
        return False
    return True


def git_output(*args):
    """Return stdout of a git command, or None when git is unavailable."""
    try:
        result = subprocess.run(
            ["git", *args], cwd=REPO_ROOT,
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Detect the newest Medicare Advantage source files, record them "
            "in .env, validate them, and run the full seeding pipeline."
        )
    )
    parser.add_argument(
        "--source-dir", default=None, metavar="DIR",
        help=f"Directory to scan for source CSVs (default: {DEFAULT_SOURCE_DIR}).",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Detect, validate and report, but write no .env and no payer files.",
    )
    parser.add_argument(
        "--allow-dirty", action="store_true",
        help="Proceed even when the git working tree has uncommitted changes.",
    )
    parser.add_argument(
        "--skip-tests", action="store_true",
        help="Skip the unit test suite (not recommended).",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Continue even when pre-flight checks report errors.",
    )
    return parser.parse_args(argv)


def report_detection(*, source_dir, by_role, unknown, chosen):
    """Print what was found and what was selected."""
    heading(f"1. Detecting source files in {source_dir}")

    if not by_role and not unknown:
        print("  No CSV files found.")
        return

    for role in source_detect.REQUIRED_ROLES:
        candidates = by_role.get(role) or []
        label = source_detect.ROLE_LABELS[role]
        print(f"\n  {label}")
        if not candidates:
            print("    (none found)")
            continue
        for index, path in enumerate(candidates):
            marker = "USING  ->" if path == chosen.get(role) else "  older  "
            print(f"    {marker} {os.path.basename(path)}")

    derived = by_role.get(source_detect.ROLE_DERIVED) or []
    if derived:
        print(f"\n  {source_detect.ROLE_LABELS[source_detect.ROLE_DERIVED]}")
        for path in derived:
            print(f"    skipped   {os.path.basename(path)}")

    if unknown:
        print("\n  Unrecognised files (ignored)")
        for path, header in unknown:
            preview = ", ".join(header[:4]) if header else "(empty or unreadable)"
            print(f"    ?         {os.path.basename(path)}")
            print(f"              header: {preview}")


def run_preflight(*, chosen):
    """Run every pre-flight check and return the list of findings."""
    heading("2. Pre-flight checks")

    import seed  # imported here so sys.path is already prepared

    findings = []

    monthly_path = chosen[source_detect.ROLE_MONTHLY]
    fhir_path = chosen[source_detect.ROLE_FHIR]
    mpf_path = chosen[source_detect.ROLE_MPF]

    monthly_rows = source_checks.read_rows(path=monthly_path)
    fhir_rows = source_checks.read_rows(path=fhir_path)
    mpf_rows = source_checks.read_rows(path=mpf_path)

    # The two URL files share a schema, so they share checks.
    for path, rows in ((fhir_path, fhir_rows), (mpf_path, mpf_rows)):
        findings += source_checks.check_contract_id_format(path=path, rows=rows)
        findings += source_checks.check_single_contract_year(path=path, rows=rows)
        findings += source_checks.check_duplicate_contract_ids(path=path, rows=rows)

    findings += source_checks.check_response_formats(path=mpf_path, rows=mpf_rows)

    findings += source_checks.check_organization_name_drift(
        path=monthly_path,
        rows=monthly_rows,
        output_base_dir=OUTPUT_BASE_DIR,
        safe_name=seed.safe_name,
        normalize_legal_name=seed.normalize_legal_name,
    )

    errors = [f for f in findings if f.is_error]
    warnings = [f for f in findings if not f.is_error]

    if not findings:
        print("  All checks passed.")
    for finding in errors + warnings:
        print(f"\n  [{finding.severity}] {finding.message}")
        for line in finding.detail:
            print(f"      - {line}")

    print(f"\n  {len(errors)} error(s), {len(warnings)} warning(s)")
    return findings


def snapshot_curated_files():
    """Return {path: sha256} for every curated (is_seeded not true) file.

    Taken before the seed runs and compared afterwards.  The seed is supposed
    to leave these completely alone; this proves it did.
    """
    import hashlib
    import json

    snapshot = {}
    if not os.path.isdir(OUTPUT_BASE_DIR):
        return snapshot
    for dir_name in sorted(os.listdir(OUTPUT_BASE_DIR)):
        payer_dir = os.path.join(OUTPUT_BASE_DIR, dir_name)
        if not os.path.isdir(payer_dir):
            continue
        for file_name in sorted(os.listdir(payer_dir)):
            if not file_name.endswith(".well_known_payer.json"):
                continue
            path = os.path.join(payer_dir, file_name)
            try:
                with open(path, "rb") as handle:
                    raw = handle.read()
                doc = json.loads(raw.decode("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if doc.get("is_seeded", False) is not True:
                snapshot[path] = hashlib.sha256(raw).hexdigest()
    return snapshot


def verify_curated_unchanged(*, before):
    """Confirm every curated file is byte identical to its pre-run snapshot."""
    import hashlib

    changed = []
    for path, digest in sorted(before.items()):
        try:
            with open(path, "rb") as handle:
                current = hashlib.sha256(handle.read()).hexdigest()
        except OSError:
            changed.append(f"{os.path.relpath(path, REPO_ROOT)} (now unreadable)")
            continue
        if current != digest:
            changed.append(os.path.relpath(path, REPO_ROOT))

    print(f"  Curated files checked: {len(before)}")
    if changed:
        print("  !! CURATED FILES WERE MODIFIED — this should never happen:")
        for item in changed:
            print(f"     - {item}")
        return False
    print("  All curated files are byte identical. ")
    return True


def check_git_clean(*, allow_dirty):
    """Warn, or stop, when the working tree has uncommitted changes.

    The seed rewrites files in place and git history is the only audit and
    rollback mechanism, so starting from a clean tree is what makes an
    unwanted result recoverable.
    """
    status = git_output("status", "--porcelain")
    if status is None:
        print("  Not a git repository (or git unavailable); skipping check.")
        return True
    dirty = [line for line in status.splitlines() if line.strip()]
    if not dirty:
        print("  Working tree is clean.")
        return True

    print(f"  Working tree has {len(dirty)} uncommitted change(s):")
    for line in dirty[:15]:
        print(f"     {line}")
    if len(dirty) > 15:
        print(f"     ... and {len(dirty) - 15} more")

    if allow_dirty:
        print("\n  --allow-dirty given; continuing anyway.")
        return True
    print(
        "\n  Refusing to run. The seed rewrites files in place and git is the "
        "\n  only rollback mechanism. Commit or stash first, or pass --allow-dirty."
    )
    return False


def main(argv=None):
    args = parse_args(argv)
    source_dir = os.path.abspath(args.source_dir) if args.source_dir else DEFAULT_SOURCE_DIR

    print(RULE)
    print("Medicare Advantage reseed")
    print(RULE)
    print(f"  Repository:  {REPO_ROOT}")
    print(f"  Source dir:  {source_dir}")
    print(f"  Output dir:  {OUTPUT_BASE_DIR}")
    if args.dry_run:
        print("  MODE:        DRY RUN (no .env written, no payer files written)")

    if not os.path.isdir(source_dir):
        raise SystemExit(f"\nERROR: source directory not found: {source_dir}")

    # --- 1. detect -------------------------------------------------------
    by_role, unknown = source_detect.scan_source_dir(source_dir=source_dir)
    chosen = source_detect.select_latest(by_role=by_role)
    report_detection(
        source_dir=source_dir, by_role=by_role, unknown=unknown, chosen=chosen,
    )

    missing = source_detect.missing_roles(chosen=chosen)
    if missing:
        print()
        for role in missing:
            print(f"ERROR: no file found for the {source_detect.ROLE_LABELS[role]}.")
        raise SystemExit(
            "\nCannot continue. Add the missing file(s) to "
            f"{source_dir} and run again."
        )

    # --- 2. pre-flight ---------------------------------------------------
    findings = run_preflight(chosen=chosen)
    errors = [f for f in findings if f.is_error]
    if errors and not args.force:
        raise SystemExit(
            "\nStopping because of the error(s) above. Fix the source data, "
            "or pass --force to proceed anyway."
        )
    if errors:
        print("\n  --force given; continuing despite errors.")

    # --- 3. git safety ---------------------------------------------------
    heading("3. Git working tree")
    if not args.dry_run:
        if not check_git_clean(allow_dirty=args.allow_dirty):
            raise SystemExit(1)
    else:
        print("  Skipped (dry run).")

    # --- 4. write .env ---------------------------------------------------
    heading("4. Recording the selection in .env")
    env_values = {
        seed_env.VAR_MONTHLY_REPORT: seed_env.to_env_value(
            path=chosen[source_detect.ROLE_MONTHLY]),
        seed_env.VAR_FHIR_API_URLS: seed_env.to_env_value(
            path=chosen[source_detect.ROLE_FHIR]),
        seed_env.VAR_MPF_URLS: seed_env.to_env_value(
            path=chosen[source_detect.ROLE_MPF]),
    }
    for name in seed_env.ALL_VARS:
        print(f"  {name}={env_values[name]}")
    if args.dry_run:
        print(f"\n  Would write: {seed_env.ENV_PATH}")
    else:
        seed_env.write_env_file(values=env_values)
        print(f"\n  Wrote: {seed_env.ENV_PATH}")

    return run_pipeline(args=args, chosen=chosen)


def run_pipeline(*, args, chosen):
    """Run the tests, rollup, seed and reports. Returns a process exit code."""
    python = sys.executable

    # --- 5. tests --------------------------------------------------------
    heading("5. Test suite")
    if args.skip_tests:
        print("  Skipped (--skip-tests).")
    else:
        if not run_step(
            label="unit tests",
            argv=[python, "-m", "unittest", "discover", "-s", TESTS_DIR],
        ):
            raise SystemExit(
                "\nStopping: the test suite must pass before reseeding."
            )

    # --- 6. contract rollup ---------------------------------------------
    heading("6. Contract level rollup")
    print(f"  {os.path.relpath(ROLLUP_PATH, REPO_ROOT)}")
    if args.dry_run:
        print("  Skipped (dry run).")
    else:
        os.makedirs(REPORTS_DIR, exist_ok=True)
        if not run_step(
            label="extract_payers.py",
            argv=[
                python,
                os.path.join(SCRIPT_DIR, "extract_payers.py"),
                chosen[source_detect.ROLE_MONTHLY],
                ROLLUP_PATH,
            ],
        ):
            raise SystemExit(1)

    # --- 7. seed ---------------------------------------------------------
    heading("7. Seeding payer index files")
    curated_before = snapshot_curated_files()
    print(f"  Curated files that must not change: {len(curated_before)}")
    for path in sorted(curated_before)[:10]:
        print(f"     {os.path.relpath(path, REPO_ROOT)}")

    # The resolved paths are passed explicitly rather than relying on the
    # .env, so that a dry run (which writes no .env) still seeds from the
    # files that were actually detected.
    seed_argv = [
        python, os.path.join(SCRIPT_DIR, "seed.py"),
        "--monthly-report", chosen[source_detect.ROLE_MONTHLY],
        "--fhir-api-urls", chosen[source_detect.ROLE_FHIR],
        "--mpf-urls", chosen[source_detect.ROLE_MPF],
    ]
    if args.dry_run:
        seed_argv.append("--dry-run")
    if not run_step(label="seed.py", argv=seed_argv):
        raise SystemExit(1)

    # --- 8. verify curated files untouched -------------------------------
    heading("8. Verifying curated files were not overwritten")
    if args.dry_run:
        print("  Skipped (dry run).")
    elif not verify_curated_unchanged(before=curated_before):
        raise SystemExit(
            "\nSTOP: curated data changed. Inspect `git diff` and restore "
            "before committing."
        )

    # --- 9. reports ------------------------------------------------------
    heading("9. Regenerating reports")
    if args.dry_run:
        print("  Skipped (dry run).")
    elif not run_step(
        label="same_payer_different_plans_report.py",
        argv=[python, os.path.join(TOOLS_DIR, "same_payer_different_plans_report.py")],
    ):
        raise SystemExit(1)

    # --- 10. summary -----------------------------------------------------
    heading("10. Done")
    if args.dry_run:
        print("  Dry run complete. Nothing was written.")
        print("  Re-run without --dry-run to apply.")
        return 0

    diffstat = git_output("diff", "--stat")
    if diffstat is not None:
        changed = [line for line in diffstat.splitlines() if line.strip()]
        print(f"  git diff --stat ({max(len(changed) - 1, 0)} file(s) changed)")
        for line in changed[-25:]:
            print(f"    {line}")
    untracked = git_output("ls-files", "--others", "--exclude-standard")
    if untracked:
        new_files = [line for line in untracked.splitlines() if line.strip()]
        if new_files:
            print(f"\n  New untracked file(s): {len(new_files)}")
            for line in new_files[:15]:
                print(f"    {line}")

    print("\n  Review `git diff` and commit deliberately.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
