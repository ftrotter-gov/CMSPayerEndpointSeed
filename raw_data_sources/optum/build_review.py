"""Rebuild United's local review files from its EIN-based submission and public sources."""

from collections import namedtuple
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
from uuid import UUID
from xml.etree import ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from tools.FPI_maker_cli import generate_fpi

WORK = ROOT / "working_data"
REVIEW = WORK / "United"
MA = ROOT / "payer_index_files" / "medicare_advantage"
SYSTEM = "https://directory.cms.gov/payer_identification_system/"
MLR = WORK / "cms-mlr-2024.zip"
WORKBOOK = WORK / "Optum Real Payer List by API.xlsx"
FLEX = "https://flex.optum.com/fhir/R4/"
SANDBOX = "https://test.flex-nonprod.optum.com/fhir/R4/"
P2P = "davinci_pdex_payer_endpoint#2.1"
CONTACT = "https://www.uhc.com/contact-us"
CLAIMS_LIST = (
    "https://www.uhcprovider.com/content/dam/provider/docs/public/resources/edi/"
    "Payer-List-UHC-Affiliates-Strategic-Alliances.pdf"
)
OPTUM_LINKS = {
    "ndh_meta_fhir_signup_url": (
        "https://marketplace.optum.com/products/optum-real-for-medical/"
        "optum-real-apis-for-medical-providers"
    ),
    "ndh_meta_documentation_url": "https://www.uhc.com/legal/interoperability-apis",
}
PENDING = "PLACEHOLDER-PENDING-CONFIRMATION"


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def mlr_markets():
    """Keep markets with positive annual member months, by state and EIN."""
    if hashlib.sha256(MLR.read_bytes()).hexdigest() != (
        "d2fe4d2e805cf6c6363f3406450019dc134eef23909ac608f169872de679d595"
    ):
        raise ValueError("Review changes to the 2024 CMS reporting file before using it")
    with zipfile.ZipFile(MLR) as archive:
        def read(name):
            with archive.open(name + ".csv") as stream:
                yield from csv.DictReader(io.TextIOWrapper(stream, encoding="cp1252"))

        key = "mr_submission_template_id"
        issuers = {row[key]: row for row in read("MR_Submission_Template_Header")
                   if re.fullmatch("[A-Z]{2}", row["business_state"])}
        markets = {}
        for row in read("Part1_2_Summary_Data_Premium_Claims"):
            if row["row_lookup_code"] != "MEMBER_MONTHS" or row[key] not in issuers:
                continue
            issuer = issuers[row[key]]
            states = markets.setdefault(issuer["federal_ein"], {})
            for market in ("individual", "small_group", "large_group"):
                if float(row[f"cmm_{market}_yearly"] or 0) > 0:
                    states.setdefault(market, set()).add(issuer["business_state"])
    return markets


def routing_ids():
    """Read only payer labels and IDs from the two FHIR workflow sheets in v10."""
    if hashlib.sha256(WORKBOOK.read_bytes()).hexdigest() != (
        "ca26c0ff78df29827649ce7d9958fc1a13feb1278d8e40d1f8d645dea2a53b1b"
    ):
        raise ValueError("Recheck the workbook version, sheet layout and ID formats")
    with zipfile.ZipFile(WORKBOOK) as z:
        def xml(name):
            return ET.fromstring(z.read("xl/" + name + ".xml"))

        strings = ["".join(si.itertext()) for si in xml("sharedStrings")]
        styles = xml("styles")
        formats = {fmt.get("numFmtId"): fmt.get("formatCode")
                   for fmt in styles.find("{*}numFmts")}
        sheets = xml("workbook").find("{*}sheets")
        for idx, section, start, stop in (
            (3, "UnitedHealthcare", 6, 20),
            # Only the direct and delegated physical health IDs belong in this review.
            (3, "Optum line of business", 28, 29),
            (4, "Provider Access", 3, 79),
        ):
            sheet = xml(f"worksheets/sheet{idx}")
            for n in range(start, stop + 1):
                def cell(col):
                    c = sheet.find(f".//{{*}}c[@r='{col}{n}']")
                    value = c.findtext("{*}v")
                    if c.get("t") == "s":
                        return strings[int(value)]
                    style = styles.find("{*}cellXfs")[int(c.get("s", 0))]
                    if formats.get(style.get("numFmtId")) == "00000":
                        return value.zfill(5)
                    return value

                yield dict(sheet=sheets[idx-1].get("name"), section=section, row=n,
                           payer_id=cell("B"), workbook_label=" ".join(cell("A").split()))


def concrete(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and bool(parts.hostname) and
            not re.search(r"[\s{}\[\]<>]|PLACEHOLDER|PENDING", unquote(url), re.I))


PROVIDER = "davinci_pdex_provider_endpoint#1.1"
DTR = "davinci_dtr_qpackage_endpoint#1.2"
PAS = "davinci_pas_submission_endpoint#1.2"
ENVIRONMENTS = {
    "index_endpoints": "apigw.optum.com",
    "index_endpoints_sandbox": "sandbox-apigw.optum.com",
}


def reviewed_bases(template_doc, rows):
    """Substitute only in submitted FHIR URLs, preserving the full keys and versions."""
    results = {}
    for row in rows:
        payer_id = row["payer_id"]
        if not re.fullmatch(r"[A-Za-z0-9]+", payer_id):
            raise ValueError(f"Unexpected payer ID {payer_id!r}")
        keys = (PROVIDER,) if row["section"] == "Provider Access" else (DTR, PAS)
        entry = results.setdefault(payer_id, {})
        for scope, host in ENVIRONMENTS.items():
            urls = entry.setdefault(scope, {})
            for key in keys:
                template = template_doc[scope][key]
                url = template.replace("{payerId}", payer_id).replace("{lob}", "ph")
                path = "fhirprovideraccess/v1" if key == PROVIDER else "fhirpriorauth/v1/fhirpa"
                if url != f"https://{host}/oihub/{path}/R4/{payer_id}/ph/":
                    raise ValueError(f"Review the submitted {scope} URL for {key}")
                urls[key] = url
    return results


def group_proposals(doc, matches, bases):
    """Limit each proposed route to the exact submitted plans in the evidence."""
    master = doc["identifier"][0]
    fpi = master["value"]
    doc["identifier"].insert(1, dict(system=SYSTEM + "ein", value=master["fpi_source_value"],
                                     is_fpi=False, parent_fpi=fpi))
    by_payer = {}
    for group in doc["plan_groups"]:
        # The original groups repeat the FPI's own search terms. Keep them
        # only on the FPI (PG-080). Stop if new plan-specific terms appear.
        if set(group.get("plan_group_string_search_match", [])) - set(master["payer_level_string_search_matches"]):
            raise ValueError(f"Review additional group search terms for {fpi}")
        for plan in group["plan_identifiers"]:
            match = matches.get(canonical_plan(plan["value"]))
            payer_id = match["claims_payer_id"] if match else None
            by_payer.setdefault(payer_id, []).append(plan)

    doc["unlisted_plan_endpoint_keys"] = []
    doc["unlisted_plan_endpoint_keys_sandbox"] = []
    doc["plan_groups"] = []
    for payer_id, members in sorted(by_payer.items(), key=lambda item: item[0] is None):
        group = dict(plan_endpoints={})
        if payer_id:
            doc["identifier"].append(dict(
                system=SYSTEM + "x12_payer_id", value=payer_id, is_fpi=False, parent_fpi=fpi,
                notes="Claims ID for the matched plans. The FHIR routes are proposals for review.",
                lookup_url=CLAIMS_LIST,
            ))
            for scope in ENVIRONMENTS:
                group[scope.replace("index_", "plan_")] = bases[payer_id][scope].copy()
            group["plan_endpoints"].update(OPTUM_LINKS)
        group["plan_identifiers"] = members
        doc["plan_groups"].append(group)


def check_index(doc, matches, bases):
    """Check identity, grouping and effective URLs for this submission before writing."""
    master, *crosswalk = doc["identifier"]
    fpi = master["value"]
    if (doc["resourceType"] != "http://hl7.org/fhir/us/fast-ndh/StructureDefinition/NDHPayerWellknownDefinition"
            or doc["copied_from_url"] is not None or master["system"] != SYSTEM + "fpi"
            or master["is_fpi"] is not True or not concrete(master["payerContactWebsite"])
            or not master["payer_level_string_search_matches"] or not doc["plan_groups"]):
        raise ValueError(f"Check the payer index for {fpi}")
    for entry in crosswalk:
        if (entry["is_fpi"] is not False or entry["parent_fpi"] != fpi
                or not entry["value"] or entry["system"] not in {
                    SYSTEM + "cms_contract_id", SYSTEM + "ein", SYSTEM + "x12_payer_id"
                }):
            raise ValueError(f"Invalid crosswalk for {fpi}")

    production_sets = set()
    expected_ids = set()
    for group in doc["plan_groups"]:
        production = doc["index_endpoints"] | group["plan_endpoints"]
        signature = tuple(sorted(production.items()))
        if not group["plan_identifiers"] or signature in production_sets:
            raise ValueError(f"Empty or duplicate production group in {fpi}")
        production_sets.add(signature)
        for plan in group["plan_identifiers"]:
            if (plan["system"] != SYSTEM + "cms_contract_id/plan/plan_id"
                    or not plan["plan_name"].strip() or plan["parent_fpi"] != fpi
                    or str(UUID(plan["f_plan_id"], version=4)) != plan["f_plan_id"]):
                raise ValueError(f"Check plan identity in {fpi}")
            evidence = matches.get(canonical_plan(plan["value"]))
            payer_id = evidence["claims_payer_id"] if evidence else None
            if payer_id:
                expected_ids.add(payer_id)
            for scope in ENVIRONMENTS:
                effective = doc[scope] | group.get(scope.replace("index_", "plan_"), {})
                actual = {k: v for k, v in effective.items() if k in (DTR, PAS, PROVIDER)}
                expected = bases[payer_id][scope] if payer_id else {}
                if actual != expected or not all(concrete(url) for url in effective.values()):
                    raise ValueError(f"Unexpected {scope} route for {plan['value']}")
    if expected_ids != {i["value"] for i in crosswalk if i["system"] == SYSTEM + "x12_payer_id"}:
        raise ValueError(f"Check claims crosswalk for {fpi}")


def build_endpoints(doc):
    # Limit the conversion to the reviewed United submission. Do not infer
    # payer-specific routes from a shared brand or a claims payer ID.
    prod = doc["index_endpoints"]
    test = doc["index_endpoints_sandbox"]
    if prod[P2P] != FLEX:
        raise ValueError("Payer exchange address has changed")
    shared = ("davinci_pdex_provider_directory_endpoint#1.1", "carin_bluebutton_endpoint#2.0")
    deferred = {PROVIDER, "davinci_crd_hook_endpoint#1.1", DTR, PAS}
    for source, base in ((prod, FLEX), (test, SANDBOX)):
        metadata = {"ndh_meta_fhir_signup_url", "ndh_meta_documentation_url"} if source is prod else set()
        if set(source) != set(shared) | {P2P} | deferred | metadata:
            raise ValueError("The submission has new or missing services. Review their routing.")
        if any(concrete(source[key]) for key in deferred):
            raise ValueError("United supplied a concrete route. Review before rebuilding.")
        if source is test and source[P2P] != PENDING:
            raise ValueError("Review new sandbox routing from United")
        endpoints = {key: source[key] for key in shared}
        for flow in ("single", "bulk"):
            endpoints[f"davinci_pdex_payer_to_payer_{flow}_endpoint#2.1"] = base
        if source is prod:
            # The original submission has two sets of developer links. Use
            # the Flex links for shared services and Optum links on matched groups.
            for key, link in OPTUM_LINKS.items():
                if link not in source[key]:
                    raise ValueError(f"Missing source link {link}")
            for key, link in (("ndh_meta_fhir_signup_url", "https://flex.optum.com/portal/homepage"),
                              ("ndh_meta_documentation_url", "https://www.uhc.com/legal/interoperability-apis")):
                if link not in source[key]:
                    raise ValueError(f"Missing source link {link}")
                endpoints[key] = link
        if not all(concrete(value) for value in endpoints.values()):
            raise ValueError("Unresolved service URL")
        for key, value in endpoints.items():
            if not key.startswith("ndh_meta_") and urlsplit(value).path not in {
                "/fhir/R4/", "/fhir/sandbox/R4/", "/fhirpublic/R4/"
            }:
                raise ValueError(f"Review unexpected service path for {key}")
        source.clear()
        source.update(endpoints)


def canonical_plan(value):
    contract, pbp, segment = value.split("-")
    return f"{contract}-{int(pbp):03}-{int(segment):03}"


def write_review_guide(payers, plans, bases):
    """Keep the full files easy to find while tracking every unresolved ID."""
    filenames = {row["fpi"]: row["review_file"] for row in payers}
    routes = []
    links = []
    for payer_id, pair in sorted(bases.items()):
        matches = [p for p in plans if p["claims_payer_id"] == payer_id]
        files = sorted({filenames[p["fpi"]] for p in matches})
        services = " + ".join(label for key, label in (
            (PROVIDER, "Provider Access"), (DTR, "DTR"), (PAS, "PAS")
        ) if key in pair["index_endpoints"])
        routes.append(dict(payer_id=payer_id, services=services,
                           status="proposed" if matches else "needs plan match",
                           cms_plans=" ".join(sorted(p["cms_plan"] for p in matches)),
                           review_files=" ".join(files)))
        for filename in files:
            count = sum(filenames[p["fpi"]] == filename for p in matches)
            links.append(f"| `{payer_id}` | {count} | {services} | [Full payer index]({filename}) |")
    write_csv(REVIEW / "route_review.csv", routes)
    (REVIEW / "README.md").write_text(
        "# United payer indexes for review\n\n"
        "These are working drafts. The [payer list](payer_markets.csv) identifies all "
        "22 full Medicare indexes by EIN and FPI. The [plan inventory](plan_inventory.csv) "
        "retains all 925 submitted plans.\n\n"
        "## Proposed plan groups\n\n"
        "Open a full index below. The first plan group contains the proposed URLs. "
        "Other groups inherit only the shared services. Neither environment has "
        "default keys for unlisted plans.\n\n"
        "| Claims ID | Matched plans | Proposed services | Working file |\n"
        "| --- | ---: | --- | --- |\n" + "\n".join(links) + "\n\n"
        "The [claims evidence](plan_evidence.csv) links to guides and sample cards. "
        "Confirm the FHIR routing and plan coverage with United before publication.\n\n"
        "## Remaining work\n\n"
        "The [route review](route_review.csv) tracks all 87 IDs, including those that "
        "still need a payer and plan match. Files in [by_payer_id](by_payer_id/) "
        "are intermediate URL fragments only. [Read the source notes](../../raw_data_sources/optum/README.md).\n"
    )


Review = namedtuple("Review", "files bases plans payers claims seen_claims routes")


def assemble_review():
    """Check the source population and build the conservative review in memory."""
    routes = list(routing_ids())
    if len(routes) != 94 or len({r["payer_id"] for r in routes}) != 87:
        raise ValueError("Check workbook routing identifiers and leading zeros")
    # All 22 submissions currently share these templates. Use one source for
    # the independent per-ID examples and check each file before grouping plans.
    (reference,) = (MA / "unitedhealthcare_insurance_company").glob("*.well_known_payer.json")
    template_doc = json.loads(reference.read_text())
    bases = reviewed_bases(template_doc, routes)
    markets = mlr_markets()
    with (HERE / "company_sources.csv").open() as f:
        sources = {row["fpi"]: row for row in csv.DictReader(f)}
    claims = {}
    for name in ("florida_claims.csv", "sample_cards.csv"):
        with (HERE / name).open() as f:
            for row in csv.DictReader(f):
                if row["cms_plan"] in claims:
                    raise ValueError(f"Review duplicate evidence for {row['cms_plan']}")
                claims[row["cms_plan"]] = row
    # An exact overlap is useful for review, never sufficient to assign an API.
    auth_ids = {r["payer_id"] for r in routes if r["section"] == "UnitedHealthcare"}
    if not {r["claims_payer_id"] for r in claims.values()} <= auth_ids:
        raise ValueError("Claims identifiers no longer overlap the prior authorization list")
    files, plans, payers, ids, seen_claims = {}, [], [], set(), set()
    if len(claims) != 19 or len(sources) != 22:
        raise ValueError("Check the payer and plan evidence lists")
    for path in sorted(MA.glob("*/*.well_known_payer.json")):
        doc = json.loads(path.read_text())
        fp = [i for i in doc.get("identifier", []) if i["is_fpi"] and i["value"] in sources]
        if not fp:
            continue
        (master,) = fp
        fpi = master["value"]
        ein = master["fpi_source_value"]
        info = sources[fpi]
        if (master["fpi_source_system"] != SYSTEM + "ein" or
                generate_fpi(system_id="EIN", payer_id_value=ein) != fpi or
                master["payerLegalName"] != info["payer"] or doc["is_seeded"] or
                doc["line_of_business"] != "medicare_advantage"):
            raise ValueError(f"Check United master identity in {path}")
        contracts = {i["value"] for i in doc["identifier"]
                     if i["system"] == SYSTEM + "cms_contract_id" and i["parent_fpi"] == fpi}
        if len(contracts) != len(doc["identifier"]) - 1:
            raise ValueError(f"Review additional payer identifiers in {path}")
        if master["payerContactWebsite"] == PENDING:
            master["payerContactWebsite"] = CONTACT
        for scope in ENVIRONMENTS:
            for key in (PROVIDER, DTR, PAS):
                if doc[scope][key] != template_doc[scope][key]:
                    raise ValueError(f"Independent routing in {path} needs review")
        build_endpoints(doc)
        before = len(plans)
        for group in doc["plan_groups"]:
            if group["plan_endpoints"] or group.get("plan_endpoints_sandbox"):
                raise ValueError(f"Review plan-specific routing before changing {path}")
            for plan in group["plan_identifiers"]:
                cms = canonical_plan(plan["value"])
                if (plan["parent_fpi"] != fpi or cms.split("-")[0] not in contracts
                        or plan["f_plan_id"] in ids):
                    raise ValueError(f"Check plan identity {cms}")
                ids.add(plan["f_plan_id"])
                if plan.get("plan_website") == PENDING:
                    del plan["plan_website"]
                match = claims.get(cms, {})
                if match:
                    if cms in seen_claims or match["fpi"] != fpi:
                        raise ValueError(f"Unexpected claims assignment {cms}")
                    seen_claims.add(cms)
                plans.append(dict(cms_plan=cms, submitted_value=plan["value"],
                                  plan_name=plan["plan_name"], f_plan_id=plan["f_plan_id"],
                                  payer=info["payer"], fpi=fpi, ein=ein,
                                  claims_payer_id=match.get("claims_payer_id", ""),
                                  evidence_year=match.get("guide_year", ""),
                                  optum_fhir_route="proposed" if match else "unconfirmed"))
        group_proposals(doc, claims, bases)
        check_index(doc, claims, bases)
        states = markets.get(ein.replace("-", ""), {})
        payers.append(dict(payer=info["payer"], fpi=fpi, ein=ein, submitted_line=doc["line_of_business"],
                           contracts=" ".join(sorted(contracts)), plans=len(plans) - before,
                           **{m + "_2024": " ".join(sorted(states.get(m, [])))
                              for m in ("individual", "small_group", "large_group")},
                           marketplace_disclosure=info["marketplace_disclosure"],
                           medicaid_evidence=info["medicaid_evidence"], review_file=path.name))
        data = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
        if re.search(r"PLACEHOLDER|PENDING|%7[BD]", data, re.I) or any(
            not concrete(url) for url in re.findall(r'"(https?://[^"]+)"', data)
            if not url.startswith("http://hl7.org/")
        ):
            raise ValueError(f"Unresolved value in {path}")
        files[path.name] = data

    guide_only = {"H1045-064-000", "H5420-006-000", "H5420-015-000", "H5420-016-000"}
    if ({p["fpi"] for p in payers} != set(sources) or len(files) != 22 or len(ids) != 925
            or len({c for p in payers for c in p["contracts"].split()}) != 60
            or claims.keys() - seen_claims != guide_only):
        raise ValueError("Source population changed. Review the United submission before rebuilding.")
    return Review(files, bases, plans, payers, claims, seen_claims, routes)


def build():
    files, bases, plans, payers, claims, seen_claims, routes = assemble_review()
    REVIEW.mkdir(parents=True, exist_ok=True)
    examples = REVIEW / "by_payer_id"
    examples.mkdir(exist_ok=True)
    for payer_id, pair in bases.items():
        (examples / f"{payer_id}.json").write_text(json.dumps(pair, indent=2) + "\n")
    for filename, content in files.items():
        (REVIEW / filename).write_text(content)
    for key, row in claims.items():
        row["in_submission"] = "yes" if key in seen_claims else "no"
    write_csv(REVIEW / "plan_evidence.csv", list(claims.values()))
    write_csv(REVIEW / "florida_claims.csv", [row for row in claims.values()
                                             if row["claims_payer_id"] in {"65088", "78857"}])
    write_csv(REVIEW / "plan_inventory.csv", sorted(plans, key=lambda row: row["cms_plan"]))
    write_csv(HERE / "payer_markets.csv", payers)
    write_csv(HERE / "fhir_payer_ids.csv", routes)
    write_csv(REVIEW / "payer_markets.csv", payers)
    write_csv(REVIEW / "fhir_payer_ids.csv", routes)
    write_review_guide(payers, plans, bases)
    print(f"{len(files)} full payer indexes, {len(plans)} plans, {len(seen_claims)} proposed plan routes")


if __name__ == "__main__":
    build()
