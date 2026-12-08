#!/usr/bin/env python3
"""
Test suite for tools/f_plan_id_ledger.py

These are regression tests for the InsurancePlan churn caused by the
UnitedHealth Group FPI re-anchor submission (commit 2eb12d3): a curated
re-anchor rewrote every FPI (and therefore every FPI-named filename) and
authored fresh random f_plan_ids, so every downstream reference to those plans
churned.  The durable ledger fixes that by keying reuse on the plan `value`
(the CMS contract-plan id), which is invariant to FPI re-anchoring, file
renames and payer-name changes.

Run with either of:

    python3 tools/tests/test_f_plan_id_ledger.py
    python3 -m unittest discover -s tools/tests
"""

import json
import os
import sys
import tempfile
import unittest
import uuid

# Make tools/ importable regardless of where the tests are run from.
_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_TOOLS_DIR = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from f_plan_id_ledger import (  # noqa: E402
    backfill_f_plan_ids,
    collect_f_plan_ids,
    load_published_f_plan_ids,
    resolve_f_plan_id,
)

UUIDV4_VERSION_NIBBLE = "4"


def _plan(value, f_plan_id=None, parent_fpi="fpi-x"):
    entry = {
        "system": "https://directory.cms.gov/payer_identification_system/cms_contract_id/plan/plan_id",
        "value": value,
        "parent_fpi": parent_fpi,
    }
    if f_plan_id is not None:
        entry["f_plan_id"] = f_plan_id
    return entry


def _doc(*plan_entries, fpi="fpi-x", is_seeded=True):
    return {
        "copied_from_url": None,
        "resourceType": "rt",
        "identifier": [{"system": "...fpi", "value": fpi, "is_fpi": True}],
        "plan_groups": [{"plan_identifiers": list(plan_entries), "plan_endpoints": {}}],
        "is_seeded": is_seeded,
    }


def _write_well_known(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)


class TestCollectAndResolve(unittest.TestCase):
    def test_collect_first_seen_wins(self):
        ledger = {}
        collect_f_plan_ids(_doc(_plan("H1-001", "id-a")), ledger)
        # A duplicate value scanned later must NOT overwrite the first-seen id.
        collect_f_plan_ids(_doc(_plan("H1-001", "id-b")), ledger)
        self.assertEqual(ledger["H1-001"], "id-a")

    def test_collect_skips_entries_without_value_or_id(self):
        ledger = {}
        collect_f_plan_ids(_doc(_plan("H1-001"), _plan(None, "orphan")), ledger)
        self.assertEqual(ledger, {})

    def test_resolve_reuses_published_id(self):
        ledger = {"H1-001": "kept-id"}
        self.assertEqual(resolve_f_plan_id("H1-001", ledger), "kept-id")

    def test_resolve_mints_uuidv4_for_new_value(self):
        minted = resolve_f_plan_id("H9-999", {})
        parsed = uuid.UUID(minted)
        self.assertEqual(parsed.version, 4)
        # Minting twice for the same unseen value yields DIFFERENT ids (random),
        # which is exactly why minting must be the last resort.
        self.assertNotEqual(minted, resolve_f_plan_id("H9-999", {}))


class TestTreeWideLedger(unittest.TestCase):
    def test_scans_whole_tree_not_one_dir(self):
        with tempfile.TemporaryDirectory() as base:
            _write_well_known(
                os.path.join(base, "payer_a", "payer_a_fpi1.well_known_payer.json"),
                _doc(_plan("H1-001", "id-1"), fpi="fpi1"),
            )
            _write_well_known(
                os.path.join(base, "payer_b", "payer_b_fpi2.well_known_payer.json"),
                _doc(_plan("H2-001", "id-2"), fpi="fpi2"),
            )
            ledger = load_published_f_plan_ids(base_dir=base)
            self.assertEqual(ledger, {"H1-001": "id-1", "H2-001": "id-2"})

    def test_missing_dir_returns_empty(self):
        self.assertEqual(
            load_published_f_plan_ids(base_dir="/no/such/dir/anywhere"), {}
        )

    def test_malformed_file_is_skipped_not_fatal(self):
        with tempfile.TemporaryDirectory() as base:
            good = os.path.join(base, "p", "p_fpi.well_known_payer.json")
            _write_well_known(good, _doc(_plan("H1-001", "id-1")))
            bad = os.path.join(base, "p", "broken.well_known_payer.json")
            os.makedirs(os.path.dirname(bad), exist_ok=True)
            with open(bad, "w", encoding="utf-8") as handle:
                handle.write("{ not valid json ")
            ledger = load_published_f_plan_ids(base_dir=base)
            self.assertEqual(ledger, {"H1-001": "id-1"})


class TestReanchorRegression(unittest.TestCase):
    """The core UHC-churn regression: a re-anchor must preserve ids by plan value."""

    def test_reanchor_preserves_id_across_new_fpi_and_filename(self):
        with tempfile.TemporaryDirectory() as base:
            # Published state: payer seeded under a LEGAL_NAME_HASH FPI.
            _write_well_known(
                os.path.join(base, "uhc", "uhc_seedfpi.well_known_payer.json"),
                _doc(_plan("H1-001", "original-id"), fpi="seedfpi"),
            )
            ledger = load_published_f_plan_ids(base_dir=base)

            # Re-anchor: brand-new curated doc under a DIFFERENT FPI, authored with a
            # fresh random f_plan_id (what the UHC submission actually did).
            reanchored = _doc(
                _plan("H1-001", "freshly-minted-wrong-id", parent_fpi="realfpi"),
                fpi="realfpi",
                is_seeded=False,
            )
            carried, minted = backfill_f_plan_ids(reanchored, ledger=ledger)

            kept = reanchored["plan_groups"][0]["plan_identifiers"][0]["f_plan_id"]
            self.assertEqual(kept, "original-id")  # id survives the re-anchor
            self.assertEqual((carried, minted), (1, 0))

    def test_backfill_mints_only_for_net_new_plan(self):
        ledger = {"H1-001": "kept-id"}
        doc = _doc(
            _plan("H1-001", "stale-id"),      # known -> carried forward
            _plan("H2-NEW"),                   # new, no id -> minted
            is_seeded=False,
        )
        carried, minted = backfill_f_plan_ids(doc, ledger=ledger)
        entries = doc["plan_groups"][0]["plan_identifiers"]
        self.assertEqual(entries[0]["f_plan_id"], "kept-id")
        self.assertEqual(uuid.UUID(entries[1]["f_plan_id"]).version, 4)
        self.assertEqual((carried, minted), (1, 1))

    def test_idempotent_second_pass_is_stable(self):
        with tempfile.TemporaryDirectory() as base:
            path = os.path.join(base, "p", "p_fpi.well_known_payer.json")
            doc = _doc(_plan("H1-001"), _plan("H1-002"), is_seeded=False)
            # First pass: both are new -> minted.
            backfill_f_plan_ids(doc, ledger=load_published_f_plan_ids(base_dir=base))
            _write_well_known(path, doc)
            ids_after_first = [
                p["f_plan_id"] for p in doc["plan_groups"][0]["plan_identifiers"]
            ]
            # Second pass against the now-published tree: nothing should change.
            doc2 = _doc(_plan("H1-001"), _plan("H1-002"), is_seeded=False)
            carried, minted = backfill_f_plan_ids(
                doc2, ledger=load_published_f_plan_ids(base_dir=base)
            )
            ids_second = [
                p["f_plan_id"] for p in doc2["plan_groups"][0]["plan_identifiers"]
            ]
            self.assertEqual(ids_second, ids_after_first)
            self.assertEqual((carried, minted), (2, 0))


if __name__ == "__main__":
    unittest.main()
