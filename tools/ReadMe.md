# Tools

This directory contains scripts for generating, enriching, cleaning, and
reporting on payer well-known index files.

The repository does not yet contain the planned formal semantic validator.
Current scripts perform task-specific checks only and must not be described as
validating the complete well-known format. See
[Future Steps](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/FutureSteps.md).

## Reseeding Medicare Advantage data

`seed_medicare_advantage/go.py` is the entry point. Drop new CSVs into
`seed_medicare_advantage/source_data/` and run it from anywhere; it detects
each file's role from its header row, picks the newest of each, records the
selection in `seed_medicare_advantage/.env`, and runs the whole pipeline.
See [RunSeed.md](../RunSeed.md).

Supporting modules, all importable and individually testable:

* `go.py` — the orchestrator
* `seed.py` — the seeder itself; also runnable directly with explicit flags
* `extract_payers.py` — rolls the monthly report up to one row per contract
* `source_detect.py` — header based role detection and version selection
* `source_checks.py` — pre-flight validation of incoming source data
* `seed_env.py` — the `.env` reader and writer

`source_data/` holds source data only. Generated output goes to `reports/`.

## Lifecycle expectations

General-purpose seeders create records with `is_seeded: true` and must not
overwrite a payer directory after its record is curated. A person or curation
process must set `is_seeded` to `false` when enriching seed output.

Purpose-specific cleanup and enrichment tools should preserve curated content
outside the fields they explicitly change. Git history is the current audit
and recovery mechanism. Future tooling should add dry runs, atomic writes or
backups, validation before replacement, and change summaries.

All deterministic FPI generation must use `FPI_maker_cli.py`; other tools must
import its functions rather than reimplementing UUID namespace logic.

## Reference data

`FPI_maker_cli.py` loads the payer identifier systems list at runtime from the
Federated Payer Identifier repository's `main` branch:

<https://github.com/ftrotter-gov/FederatedPayerIdentifier/tree/main/reference_data>

This repository does not vendor that data. Running these tools therefore
requires network access. Set `FPI_REFERENCE_DATA_DIR` to a local directory
containing `current_payer_identification_systems.json` to run offline or
against a pinned revision.


Get the plan data here: 
https://www.cms.gov/data-research/statistics-trends-and-reports/medicare-advantagepart-d-contract-and-enrollment-data/monthly-enrollment-plan
