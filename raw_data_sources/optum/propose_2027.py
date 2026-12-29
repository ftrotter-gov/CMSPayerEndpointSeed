"""Propose United Medicare indexes for 2027. Never update the submitted seed."""

from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import zipfile

import build_review as source

OUTPUT = source.REVIEW / "proposed_2027"
CATALOG = Path(os.environ.get("NPD_ENDPOINT_TYPES_DIR", source.ROOT.parent / "npd_endpoint_types"))
BULK = "davinci_pdex_provider_to_payer_bulk_endpoint#2.2"
DTR = "davinci_dtr_qpackage_endpoint"
PAS = "davinci_pas_submission_endpoint"
CLAIMS = source.SYSTEM + "x12_payer_id"
CONTRACT = source.SYSTEM + "cms_contract_id"
GUIDE = "https://www.uhcprovider.com/content/dam/provider/docs/public/health-plans/medicare/2027/2027-Medicare-Advantage-QRG.pdf#page=1"
DOCS = "https://developer.optum.com/guides/optumreal-medical/overview-interoperability"

# Section A provides a website for each benefit package. Use HTTPS and
# the current public landing page for the Pennsylvania Dual program.
WEBSITES = {
    "AARPMedicarePlans.com": "https://www.aarpmedicareplans.com/",
    "UHC.com/Medicare": "https://www.uhc.com/medicare",
    "UHC.com/CommunityPlan": "https://www.uhc.com/communityplan",
    "UHC.com/PADual": "https://www.uhc.com/communityplan/pennsylvania",
    "myPreferredCare.com": "https://www.mypreferredcare.com/",
    "PCNhealth.com": "https://www.pcnhealth.com/",
    "peopleshealth.com": "https://www.peopleshealth.com/",
    "www.kelseycareadvantage.com": "https://www.kelseycareadvantage.com/",
}


def cms_rows(archive, digest, member):
    path = source.WORK / archive
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Review changes to {archive} before use")
    with zipfile.ZipFile(path) as z, z.open(member) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="cp1252"), delimiter="\t")


def cms_plans(plans):
    """Match the exact segment in Section A and the plan in the annual crosswalk."""
    contracts = {p["cms_plan"][:5] for p in plans}
    section = {}
    for row in cms_rows("pbp-benefits-2027.zip",
                        "6d8430e2ecb51acf3cc8547f12dd73506aa73f0dccf034cc3c3393868576ff47",
                        "pbp_Section_A.txt"):
        if row["pbp_a_hnumber"] not in contracts or row["pbp_a_eghp_yn"] != "2":
            continue
        key = source.canonical_plan(row["bid_id"].replace("_", "-"))
        if key in section:
            raise ValueError(f"Duplicate Section A segment {key}")
        section[key] = row
    if set(section) != {p["cms_plan"] for p in plans}:
        raise ValueError("Review the submitted census against non-employer Section A segments")

    current = defaultdict(set)
    for row in cms_rows("plan-crosswalk-2027.zip",
                        "55a392afc9144475c15993885a56177867457910a9527b14dda47640fcaf1329",
                        "PlanCrosswalk2027_10012026.txt"):
        key = row["CURRENT_CONTRACT_ID"] + "-" + row["CURRENT_PLAN_ID"]
        current[key].add((row["CURRENT_PLAN_NAME"], row["CURRENT_SNP_TYPE"]))

    for plan in plans:
        key = plan["cms_plan"]
        item = section[key]
        (name_and_type,) = current[key.rsplit("-", 1)[0]]
        name, snp = name_and_type
        if name != plan["plan_name"]:
            raise ValueError(f"2027 plan name differs from the CMS crosswalk for {key}")
        if name != item["pbp_a_plan_name"] and key != "H2001-148-000":
            raise ValueError(f"Review Section A plan name for {key}")
        if (item["pbp_a_org_name"].upper() != plan["payer"].upper()
                and key[:5] not in {"S5820", "S5921"}):
            raise ValueError(f"Review the submitting entity for {key}")
        item["snp"] = snp
    return section


def candidate(key, item, evidence):
    """Model non-delegated care only. Claims IDs are leads for payer review."""
    brand = item["pbp_a_org_marketing_name"]
    site = item["pbp_a_org_website"]
    if key[:5] in {"S5820", "S5921"}:
        return "", "Standalone Part D. Confirm New York ownership and applicable FHIR routes.", ""
    if brand == "KelseyCare Advantage":
        return "", "KelseyCare has no confirmed Optum payer ID for this workflow.", ""
    if brand not in {"UnitedHealthcare", "Peoples Health"}:
        raise ValueError(f"Review the market for {key}")

    # These Florida assignments require both a matching plan and the
    # corresponding plan administrator's site in the 2027 CMS record.
    florida = {"myPreferredCare.com": "65088", "PCNhealth.com": "78857"}
    if site in florida:
        entry = evidence[key]
        if entry["claims_payer_id"] != florida[site]:
            raise ValueError(f"Review Florida coverage for {key}")
        return florida[site], "2026 plan guide and 2027 administrator website", entry["source"] + "#page=1"

    # United's MA guide attaches the exceptions to D-SNP benefits in
    # specific states. A payer's incorporation state cannot select a route.
    if item["snp"] == "Dual-Eligible":
        states = {"Missouri": "86050", "Michigan": "95467", "Arizona": "03432"}
        geography = item["pbp_a_plan_geog_name"]
        for state, payer_id in states.items():
            if state in geography:
                return payer_id, f"2027 {state} D-SNP exception", GUIDE
    if brand == "Peoples Health":
        return "87726", "United lists 87726 for Peoples Health and marks 72126 as former", source.CLAIMS_LIST
    if brand == "UnitedHealthcare":
        return "87726", "2027 United Medicare Advantage general rule", GUIDE
    raise ValueError(f"Review the payer for {key}")


def group_for(payer_id, members, bases):
    group = {"plan_endpoints": {}}
    if payer_id:
        for scope in source.ENVIRONMENTS:
            urls = bases[payer_id][scope].copy()
            # The submitted #1.2 suffixes do not identify published releases
            # in either guide. Keep the capabilities without guessing a version.
            urls[DTR] = urls.pop(source.DTR)
            urls[PAS] = urls.pop(source.PAS)
            if source.PROVIDER in urls:
                # The guide names Provider Access v2 group match and bulk export.
                urls[BULK] = urls.pop(source.PROVIDER)
            group[scope.replace("index_", "plan_")] = urls
        group["plan_endpoints"].update(source.OPTUM_LINKS, ndh_meta_documentation_url=DOCS)
    group["plan_identifiers"] = members
    return group


def make_index(base, partitions, bases):
    """Keep each file self-contained, including when split by routing ID."""
    contracts = {p["value"][:5] for members in partitions.values() for p in members}
    identifiers = [i for i in base["identifier"] if i["system"] != CLAIMS and
                   (i["system"] != CONTRACT or i["value"] in contracts)]
    fpi = identifiers[0]["value"]
    groups = []
    for payer_id, members in partitions.items():
        if payer_id:
            identifiers.append(dict(system=CLAIMS, value=payer_id, is_fpi=False, parent_fpi=fpi,
                                    notes="Medical claims ID. Proposed for non-delegated FHIR routing only.",
                                    lookup_url=source.CLAIMS_LIST if payer_id in {"65088", "78857"} else GUIDE))
        groups.append(group_for(payer_id, members, bases))
    doc = dict(base, identifier=identifiers, plan_groups=groups)
    if len(groups) == 1:
        # A service shared by all listed plans can be read at the root.
        # Keep provider-specific signup and guidance at the group scope.
        for scope in source.ENVIRONMENTS:
            local = scope.replace("index_", "plan_")
            urls = groups[0].get(local, {})
            doc[scope] = base[scope] | {k: v for k, v in urls.items() if not k.startswith("ndh_meta_")}
            if local == "plan_endpoints":
                groups[0][local] = {k: v for k, v in urls.items() if k.startswith("ndh_meta_")}
            else:
                groups[0].pop(local, None)
    return doc


def render(doc, assignments, catalog):
    """Verify both environments independently against the submitted plan IDs."""
    fpi = doc["identifier"][0]["value"]
    contracts = {i["value"] for i in doc["identifier"] if i["system"] == CONTRACT}
    ids = {i["value"] for i in doc["identifier"] if i["system"] == CLAIMS}
    seen = set()
    signatures = set()
    for group in doc["plan_groups"]:
        production = doc["index_endpoints"] | group["plan_endpoints"]
        signature = tuple(sorted(production.items()))
        if not group["plan_identifiers"] or signature in signatures:
            raise ValueError(f"Invalid production grouping for {fpi}")
        signatures.add(signature)
        for plan in group["plan_identifiers"]:
            key = source.canonical_plan(plan["value"])
            route = assignments[key]
            pid = route["proposed_payer_id"]
            if (key in seen or plan["parent_fpi"] != fpi or key[:5] not in contracts
                    or (pid and pid not in ids) or plan["f_plan_id"] != route["f_plan_id"]
                    or not source.concrete(plan["plan_website"])):
                raise ValueError(f"Invalid identity or crosswalk for {key}")
            seen.add(key)
            for scope, host in source.ENVIRONMENTS.items():
                urls = doc[scope] | group.get(scope.replace("index_", "plan_"), {})
                for service, url in urls.items():
                    if not source.concrete(url):
                        raise ValueError(f"Unresolved URL for {key}")
                    if not service.startswith("ndh_meta_") and service.split("#")[0] not in catalog:
                        raise ValueError(f"Unknown endpoint capability {service}")
                actual = {k: v for k, v in urls.items() if "apigw.optum.com" in v}
                expected = {}
                if pid:
                    root = f"https://{host}/oihub"
                    for k in (DTR, PAS):
                        expected[k] = f"{root}/fhirpriorauth/v1/fhirpa/R4/{pid}/ph/"
                    if pid in {"87726", "86050", "95467"}:
                        expected[BULK] = f"{root}/fhirprovideraccess/v1/R4/{pid}/ph/"
                if actual != expected:
                    raise ValueError(f"Check service coverage for {key} in {scope}")
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def plan_services(files):
    """Resolve every key in each environment for every listed plan in an export."""
    result = {}
    for data in files.values():
        doc = json.loads(data)
        if doc["unlisted_plan_endpoint_keys"] or doc["unlisted_plan_endpoint_keys_sandbox"]:
            raise ValueError("The proposal must not cover unlisted plans")
        for group in doc["plan_groups"]:
            services = tuple(doc[scope] | group.get(scope.replace("index_", "plan_"), {})
                             for scope in source.ENVIRONMENTS)
            for plan in group["plan_identifiers"]:
                plan_id = plan["f_plan_id"]
                if plan_id in result:
                    raise ValueError(f"Duplicate plan across files {plan_id}")
                result[plan_id] = plan, services
    return result


def archive(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in sorted(files.items()):
            # Stable metadata makes two builds of the same inputs comparable.
            z.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)


def build():
    review = source.assemble_review()
    bases = review.bases
    section = cms_plans(review.plans)
    catalog = {r["type"] for r in json.loads((CATALOG / "endpoint_types.json").read_text())}
    assignments = {}
    for plan in review.plans:
        key = plan["cms_plan"]
        item = section[key]
        pid, reason, link = candidate(key, item, review.claims)
        assignments[key] = dict(
            cms_plan=key, submitted_id=plan["submitted_value"], plan_name=plan["plan_name"],
            f_plan_id=plan["f_plan_id"], payer=plan["payer"], fpi=plan["fpi"],
            proposed_payer_id=pid, basis=reason, source_url=link,
            benefit_area=item["pbp_a_plan_geog_name"], snp_type=item["snp"],
            cms_org_website=item["pbp_a_org_website"], cms_benefit_name=item["pbp_a_plan_name"],
            cms_org_name=item["pbp_a_org_name"],
        )
    counts = Counter(a["proposed_payer_id"] for a in assignments.values())
    if counts != {"87726": 821, "86050": 8, "95467": 6, "03432": 2,
                  "65088": 9, "78857": 3, "": 76}:
        raise ValueError(f"Review changes to the 2027 payer assignments {counts}")

    grouped, split, links = {}, {}, []
    for name, content in review.files.items():
        doc = json.loads(content)
        partitions = defaultdict(list)
        master = doc["identifier"][0]
        for group in doc["plan_groups"]:
            for plan in group["plan_identifiers"]:
                record = assignments[source.canonical_plan(plan["value"])]
                plan["plan_website"] = WEBSITES[record["cms_org_website"]]
                record["index_file"] = name
                partitions[record["proposed_payer_id"]].append(plan)
        # Present exceptions first so a reviewer can see them without scrolling.
        partitions = dict(sorted(partitions.items(), key=lambda item: (not item[0], item[0] == "87726", item[0])))
        grouped[name] = render(make_index(doc, partitions, bases), assignments, catalog)
        labels = []
        for pid, members in partitions.items():
            subdoc = make_index(doc, {pid: members}, bases)
            split[f"{pid or 'shared_only'}/{name}"] = render(subdoc, assignments, catalog)
            labels.append(f"{pid or 'shared only'} ({len(members)})")
        links.append(f"| [{master['payerLegalName']}]({name}) | {' · '.join(labels)} |")

    services = plan_services(grouped)
    if set(services) != {p["f_plan_id"] for p in review.plans} or services != plan_services(split):
        raise ValueError("The two exports must cover the same plans with identical effective URLs")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, content in grouped.items():
        (OUTPUT / name).write_text(content, encoding="utf-8")
    source.write_csv(OUTPUT / "plan_routes.csv", [assignments[k] for k in sorted(assignments)])
    archive(OUTPUT / "by_payer.zip", grouped)
    archive(OUTPUT / "by_payer_and_route.zip", split)
    (OUTPUT / "README.md").write_text(
        "# United Medicare payer indexes for 2027 review\n\n"
        "**Working proposal for non-delegated care only.** United needs to confirm "
        "which payer IDs and services apply to each plan. Physical health uses `ph` "
        "in the URL. Do not use these files to route live requests.\n\n"
        "## Start with Michigan\n\n"
        "Open [UnitedHealthcare Community Plan, Inc.]"
        "(unitedhealthcare_community_plan_inc_0058dbf5-f641-55e8-ac2a-c77fb015d64f.well_known_payer.json). "
        "Its five Michigan "
        "D-SNP segments use `95467`. The three other segments use `87726`. "
        "The EIN-based FPI is the same. Shared services appear once at the top. "
        "Each group supplies its own production and sandbox addresses.\n\n"
        "## Reading the files\n\n"
        "Each file retains United’s EIN-based FPI. Where every listed plan shares a service, "
        "its address appears in the index. Otherwise look in the plan group. "
        "No unlisted plan inherits these addresses. Provider Access uses PDex bulk 2.2. "
        "DTR and PAS await version confirmation. The original submission used `#1.2` for both.\n\n"
        "The [plan ledger](plan_routes.csv) gives the source and reason for every assignment. "
        "The 73 standalone Part D and three KelseyCare plans retain shared services only. "
        "Confirm the two-company split for S5820 and S5921 with United. "
        "For H2001-148-000 the submission and CMS crosswalk agree on WA-MA3. "
        "Section A says WA-MA02. Both names appear in the ledger.\n\n"
        "## Full indexes\n\n"
        "Use **one** of the two equivalent exports. The [payer archive](by_payer.zip) "
        "contains the same files as the links below. The [separate route archive](by_payer_and_route.zip) "
        "splits each payer at changes of routing ID. Each export contains all 925 submitted "
        "segments exactly once. [Methods and limitations](../../../raw_data_sources/optum/README.md).\n\n"
        "| Full payer index | Proposed payer ID (number of segments) |\n"
        "| --- | --- |\n" + "\n".join(links) + "\n", encoding="utf-8")
    print(f"{len(grouped)} grouped files, {len(split)} separate files, {len(assignments)} segments")
    print(counts)


if __name__ == "__main__":
    build()
