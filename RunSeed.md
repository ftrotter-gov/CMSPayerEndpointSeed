Running the Tools
===================

How to validate, regenerate the seed files, and regenerate the reports.

## Requirements

The tools are standard-library-only Python 3 and have no third-party
dependencies. There is nothing to install.

Most tools read the payer identifier reference data over the network at
runtime. See [ReferenceData.md](ReferenceData.md) for what is fetched and how
to work offline.

Run all commands from the repository root.

## Reseeding from new source data

Drop the new CSVs into
[`tools/seed_medicare_advantage/source_data/`](tools/seed_medicare_advantage/source_data)
and run:

```bash
python3 tools/seed_medicare_advantage/go.py
```

That is the whole workflow. `go.py` can be run from any directory — it locates
everything relative to its own path.

It works out which file is which by reading each CSV's **header row**, not its
filename, so the files can be named anything. When several files fill the same
role it uses the newest, preferring a `YYYY_MM` stamp in the filename over the
modification time, and prints the ones it passed over. The generated
`payer_by_ma_contract.csv` rollup is recognised and skipped rather than being
mistaken for a monthly report.

It then records its choices in `tools/seed_medicare_advantage/.env`, runs the
pre-flight checks, the test suite, the rollup, the seed and the reports, and
finally confirms that no curated file was modified.

Useful flags:

```bash
python3 tools/seed_medicare_advantage/go.py --dry-run      # change nothing
python3 tools/seed_medicare_advantage/go.py --source-dir DIR
python3 tools/seed_medicare_advantage/go.py --allow-dirty  # skip the clean-tree check
python3 tools/seed_medicare_advantage/go.py --force        # ignore check errors
```

### Pre-flight checks

These exist because `seed.py` is deliberately forgiving: it drops rows it
cannot parse and continues. That is right for a batch job and wrong when you
have just added a file, so `go.py` makes the silent cases loud.

| Check | Severity | Why it matters |
| :---- | :------- | :------------- |
| `Contract ID` is `"{ID} - {NAME}"` | error | Rows that do not match are discarded silently |
| `Response Format` is a known value | error | An unmapped value drops the URL and publishes no endpoint |
| One `Contract Year` per file | error | The column is ignored, so mixed years mean last row wins |
| A curated payer vanished | error | A rename orphans the curated file **and removes its protection** |
| Duplicate contract IDs | warning | Last row wins |
| A seeded payer vanished | warning | Ended contract; the file stays on disk as an orphan |

Errors stop the run. Pass `--force` to continue anyway.

## Running the steps individually

```bash
python3 -m unittest discover -s tools/tests          # validate FPI generation
python3 tools/seed_medicare_advantage/seed.py        # (re)generate seed files
python3 tools/same_payer_different_plans_report.py   # regenerate reports
```

`seed.py` resolves its source paths in this order, highest priority first:

1. a command line flag (`--monthly-report`, `--fhir-api-urls`, `--mpf-urls`)
2. an environment variable (`MONTHLY_REPORT_FILE`, `FHIR_API_URL_FILE`, `PAYER_URL_FILE`)
3. `tools/seed_medicare_advantage/.env`, which `go.py` writes
4. its built in defaults

See [`tools/seed_medicare_advantage/env.example`](tools/seed_medicare_advantage/env.example)
for every variable. `.env` is gitignored; `env.example` is tracked and is the
documentation.

### Validate FPI generation

```bash
python3 -m unittest discover -s tools/tests
```

Runs the test suite in [`tools/tests/`](tools/tests). Run this before and after
any change to [`tools/FPI_maker_cli.py`](tools/FPI_maker_cli.py), since all
deterministic Federated Payer Identifier generation goes through that module.

### Regenerate the seed files

```bash
python3 tools/seed_medicare_advantage/seed.py
```

Regenerates the Medicare Advantage well-known index files into
[`payer_index_files/`](payer_index_files).

### Regenerate the reports

```bash
python3 tools/same_payer_different_plans_report.py
```

Regenerates the artifacts in [`reports/`](reports). Those files are generated
output — regenerate them rather than editing them by hand.

### Regenerate the contract rollup

```bash
python3 tools/seed_medicare_advantage/extract_payers.py INPUT_CSV OUTPUT_CSV
```

Rolls the plan level monthly report up to one row per contract. `go.py` runs
this automatically and writes the result to `reports/payer_by_ma_contract.csv`;
it is generated output, so it does not live in `source_data/`.

## What the seed will not overwrite

When a payer or its representative takes over maintenance, seeding ends
for that payer. Use later CMS data for comparison and review. The
[reconciliation plan](docs/PayerReconciliation.md) describes the first
handoff and the remaining safeguards.

The seed protects curated work in three ways.

1. **A payer directory containing any curated file is skipped entirely.** A
   file counts as curated when its `is_seeded` is anything other than exactly
   `true`. The check is directory-wide because a curated file may carry an FPI
   from a different identifier system, and so a different filename.
2. **A seed-owned file that has grown extra fields is left alone.** Note the
   limit: an extra *value* inside a field the seed already writes — another
   entry in `payer_level_string_search_matches`, say — is not detected and
   will be overwritten.
3. **`f_plan_id` values are reused.** These are random UUIDs, so regenerating
   them would rewrite every plan entry and bury real changes in churn.

Nothing is ever deleted. Contracts that disappear from the source data are
reported as orphans and their files stay on disk.

The first two protections depend on the directory derived from
`Organization Name`. A rename can create a new directory and temporary
FPI, leaving the previous curated directory outside those checks. That
is why `go.py` treats a vanished curated payer as an error.

The [plan ID ledger](tools/f_plan_id_ledger.py) searches the output tree
by plan value across directories. It can carry an existing UUID through
a payer rename. Its first-match rule cannot resolve a repeated plan value
with different UUIDs. Review those cases before applying a crosswalk.

## Reviewing the results

These tools rewrite files in place, and git history is the current audit and
recovery mechanism. Check `git diff` after a run and commit deliberately, so an
unintended rewrite does not get mixed into an unrelated change.

See [`tools/ReadMe.md`](tools/ReadMe.md) for the per-tool breakdown and the
current limitations of this tooling.
