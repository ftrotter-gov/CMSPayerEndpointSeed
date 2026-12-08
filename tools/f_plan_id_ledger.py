#!/usr/bin/env python3
"""Durable f_plan_id ledger, shared by the seeder and the curation tools.

f_plan_id is a random UUIDv4.  Per the well-known format spec it is "randomly
generated (not derived from any plan attribute)", and the spec does not yet
define durable plan identity (see FutureSteps.md in the FederatedPayerIdentifier
repository).  Regenerating an f_plan_id is therefore spec-compliant, but it
churns every downstream reference to that plan -- the published FHIR resource id
derives from it -- so this repository treats a published f_plan_id as DURABLE:
once minted for a plan it is carried forward on every later run and is never
regenerated.

The ledger is keyed by the plan `value` -- the CMS contract-plan id, e.g.
"H1234-432".  That key is deliberately invariant to the events that caused past
churn: an FPI re-anchor (a payer moving off the temporary LEGAL_NAME_HASH seed
FPI onto a real-identifier FPI) changes the file's FPI-named path and the payer
directory, and a curated submission may rewrite everything else -- but the CMS
contract-plan id of a given plan does not change.  Scanning the whole output
tree (not a single payer directory) is what lets a re-anchored payer keep its
previously published plan ids.
"""

import json
import os
import uuid

WELL_KNOWN_SUFFIX = ".well_known_payer.json"


def collect_f_plan_ids(doc: dict, ledger: dict) -> dict:
    """Merge {plan value -> f_plan_id} from one parsed well-known doc into ``ledger``.

    First-seen wins (``setdefault``): a plan value maps to exactly one f_plan_id
    across the tree; if duplicates ever appear, the first scanned is
    authoritative and later copies are ignored.
    """
    for group in doc.get("plan_groups", []):
        for plan_entry in group.get("plan_identifiers", []):
            value = plan_entry.get("value")
            f_plan_id = plan_entry.get("f_plan_id")
            if value and f_plan_id:
                ledger.setdefault(value, f_plan_id)
    return ledger


def load_published_f_plan_ids(*, base_dir: str) -> dict:
    """Return {plan value -> f_plan_id} for every plan published anywhere under ``base_dir``.

    Walks ``base_dir`` recursively so plans are found regardless of which
    FPI-named file or payer directory they currently live in.  Unreadable or
    malformed files are skipped rather than aborting the scan.
    """
    ledger: dict = {}
    if not os.path.isdir(base_dir):
        return ledger
    for root, _dirs, files in os.walk(base_dir):
        for name in sorted(files):
            if not name.endswith(WELL_KNOWN_SUFFIX):
                continue
            try:
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    doc = json.load(handle)
            except (json.JSONDecodeError, OSError):
                continue
            collect_f_plan_ids(doc, ledger)
    return ledger


def resolve_f_plan_id(value: str, ledger: dict) -> str:
    """Return the durable f_plan_id for ``value``: reuse if published, else mint a new UUIDv4.

    Minting a fresh random UUIDv4 is the LAST resort, used only for a plan value
    that has never been published.  Any plan already in the ledger keeps its
    existing id -- this is what prevents re-seed / re-anchor / curated-replace
    churn.
    """
    existing = ledger.get(value)
    if existing:
        return existing
    return str(uuid.uuid4())


def backfill_f_plan_ids(doc: dict, *, ledger: dict) -> tuple:
    """Carry forward published f_plan_ids into a (possibly curated) doc, in place.

    For every plan identifier: set f_plan_id from the ledger when the plan value
    has a published id; otherwise mint one only if the entry has none.  This is
    the curated-record safeguard -- a re-anchor submission that rewrites FPIs and
    filenames must not mint new plan ids for plans that already have them.

    Returns ``(carried, minted)``: how many entries kept a published id and how
    many received a freshly minted one.
    """
    carried = 0
    minted = 0
    for group in doc.get("plan_groups", []):
        for plan_entry in group.get("plan_identifiers", []):
            value = plan_entry.get("value")
            if not value:
                continue
            published = ledger.get(value)
            if published:
                plan_entry["f_plan_id"] = published
                carried += 1
            elif not plan_entry.get("f_plan_id"):
                plan_entry["f_plan_id"] = str(uuid.uuid4())
                minted += 1
    return carried, minted
