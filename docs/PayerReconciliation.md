# Reconciling Medicare Advantage plans with payer submissions

**The next deliverable is a local well-known index for Blue Cross of
Idaho Health Service, Inc.** Show the complete candidate JSON and a comparison
with the current seed before replacing any payer file. The Availity submission
is a local input. This document records the decisions and acceptance checks.
The candidate, report fixes and broader import are still pending.

## What the two sources establish

The [Medicare Advantage snapshot at 6382733](https://github.com/ftrotter-gov/CMSPayerEndpointSeed/tree/63827338fb6c7da064705c4a04232b193bc4d22b/payer_index_files/medicare_advantage)
has 788 active indexes, four redirects and 7,422 plan entries with unique
`f_plan_id` values. There are 7,411 distinct plan `(system, value)` pairs.
Eleven pairs occur twice. Investigate collisions before using a plan value
as a lookup key across payers. See also [plan identifier formats](https://github.com/ftrotter-gov/CMSPayerEndpointSeed/issues/3).

The Availity submission describes 35 FPIs and 38 X12 payer routing codes
in nine service groups. All 38 entries presented as plans repeat a payer
crosswalk under the same parent. **None identifies a specific CMS contract
and plan in the seed.** That comparison measures explicit identifiers.
It cannot establish how many plans the services cover.

The two sources have no identical FPI values. Comparing lowercased legal
names with punctuation and spaces removed yields eight candidate matches
covering 68 seed rows. Each association still needs a crosswalk. Multiple FPIs can share a name, a brand or a service
URL. Distinct identifiers can also describe the same legal payer.

## Decisions for the first pass

* **Authority.** Accept Availity's payer identity, contact information,
  routing codes, service URLs and environment assignments for the payers
  it represents. Authorization is handled separately. Use the supplied
  production and sandbox sections even if a hostname suggests a different
  environment. Local checks cover the assembled file and routing behavior.
  They require no live calls to payer systems.
* **Scope.** Enumerate the known Medicare Advantage plans and declare
  `"line_of_business": "medicare_advantage"` in the existing category.
  The submission includes several products. Its `other` tag cannot act
  as a wildcard.
  The longer-term goal is a payer default for products with no explicit
  listing, including other lines when authorized. Today each default is
  confined to its declared line. Keep broader coverage as an
  [open design question](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/FutureSteps.md#decisions-still-open).
* **Ownership.** Once the payer or its representative assumes maintenance,
  set `is_seeded` to `false`. Seeding ends for that payer. Later CMS releases
  can flag missing, retired or changed plans for review. Preserve curated
  data and the existing plan UUIDs through payer, filename and directory
  changes. See [current safeguards](../RunSeed.md#what-the-seed-will-not-overwrite).
* **Plan details.** Keep the plan name. Omit unavailable plan websites and
  plan or group search lists. Display the owning FPI's `payerContactWebsite`
  when a plan link is absent. Keep payer aliases on the payer. Skip
  placeholders, copied payer lists and empty search arrays.

## Blue Cross of Idaho pilot

Start with the [existing index](../payer_index_files/medicare_advantage/blue_cross_of_idaho_health_service_inc/blue_cross_of_idaho_health_service_inc_9244f3ba-4304-586e-bc60-0b3e3586992d.well_known_payer.json)
and its [plan inventory](../reports/per_fpi/blue_cross_of_idaho_health_service_inc.md).
Locate the matching legal payer in the Availity submission. Select the
identifiers and plan entries whose `parent_fpi` equals that FPI's `value`
to isolate its routing code and service group. That group also serves
other payers.

| Input | Treatment in the local candidate |
|---|---|
| Temporary legal-name FPI | Record the old-to-new association. Adopt the submitted FPI and its source metadata. |
| Availity X12 payer ID | Keep as a non-FPI payer identifier under the new FPI. A payer code contributes zero plan rows. |
| CMS contracts H1302 and H1350 | Keep both contract crosswalks and point them to the new FPI. |
| Four H1302 plans and twelve H1350 plans | Preserve all 16 CMS identifiers, names and existing `f_plan_id` values. Update each `parent_fpi`. |
| Shared services | Put common URLs and developer links at index scope in the environment supplied. Explicitly select the keys that serve unlisted plans in each environment. |
| Contract-specific directory URLs | Review both contracts' URLs separately. Retain distinct applicable routes on the corresponding groups. Record any replacement or removal in the comparison. |

The [worked FPI index](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/example_wellknown_payer_index.json)
shows how to keep plans explicit alongside shared defaults.
The [FPI resolution rules](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/FederatedPayerIdentifierSpecification.md#86-endpoint-resolution)
apply to each full service key. Group plans by the effective production
endpoints. The two existing groups can merge only if their production
routes agree. A service shared with other payers remains usable. How a
shared API will accept payer and plan UUIDs is a separate interface decision.

### Local review checklist

- [ ] Build the candidate outside `payer_index_files/`. Recompute the
  selected FPI using [the repository generator](../tools/FPI_maker_cli.py).
  Trace every contract, X12 identifier and plan to exactly one in-file FPI.
  Check all 16 plan UUIDs against the original, including `H1302-004` and
  `H1350-006`. Exclude the routing-code row and its UUID from the plan list.
- [ ] Compare each effective service URL by plan and environment. Account
  for the six submitted service keys in each environment and the inherited
  developer links. The [current endpoint catalog](https://github.com/ftrotter-gov/npd_endpoint_types/blob/main/endpoint_types.json)
  distinguishes individual and bulk workflows. Record which workflow each
  generic provider or payer key represents before translating it. A shared
  URL alone cannot establish a second capability.
- [ ] Exercise both contracts, a confirmed unlisted plan and a lookup with
  only the payer and line known. Test `unlisted_plan_endpoint_keys` and
  `unlisted_plan_endpoint_keys_sandbox` independently. Listed plans honor
  overrides and `null` suppression. A confirmed unlisted plan gets only
  selected defaults. An unknown plan gets a default only when every
  applicable group agrees. Check that a contract-specific URL cannot leak
  to the other contract, another payer or a different line.
- [ ] Run the [repository tests](../RunSeed.md#running-the-steps-individually)
  and the checks above. The existing suite covers individual tools.
  A complete semantic validator remains open. Review the JSON and the
  old-to-new identity and route comparison locally before publication.

## Work before a wider import

- [ ] **Check the catalog loader.** The [published loader at 6382733](https://github.com/ftrotter-gov/CMSPayerEndpointSeed/blob/63827338fb6c7da064705c4a04232b193bc4d22b/tools/FPI_maker_cli.py)
  reads the former catalog location, which now returns a pointer. Finish
  the switch to the NPD endpoint type array and test online and offline
  loading separately from the FPI identifier registry.
- [ ] **Build a reviewed payer crosswalk.** Record the seed FPI, successor
  FPI and source, routing codes, applicable contracts, line of business and
  evidence for each association. Report unmatched and ambiguous cases,
  including repeated legal names and payers with several routing codes.
  Calculate explicit plan coverage from accepted associations only.
- [ ] **Fix [multi-payer reporting](../tools/same_payer_different_plans_report.py).**
  The parser currently combines the first legal name with the last FPI,
  pools all plans in the file and names detail pages using the legal name
  alone. In a local trial the report counted 789 FPIs instead of 823.
  Partition identifiers and plans by `parent_fpi`, resolve inherited
  endpoints, and disambiguate pages by FPI. Test a shared group, duplicate
  names, redirects and the same FPI in several lines. A synthetic fixture
  with 35 new FPIs must add 35 payers to the 788-payer baseline for a total of 823.
  Account for all 38 source routing associations once without counting
  them as CMS plans.
- [ ] **Protect the handoff.** On acceptance, follow the existing
  `new_file` redirect convention for a renamed index. Verify a dry run
  leaves a single active successor, preserves published plan IDs and
  cannot recreate the old seed. The [plan ID ledger](../tools/f_plan_id_ledger.py)
  currently takes the first matching value. Review collisions explicitly.
- [ ] **Make future comparisons repeatable.** Compare CMS plan inventories
  against maintained records without rewriting them. Report additions,
  missing plans, identifier conflicts and possible retirements for review.
  Extend explicit reconciliation to Medicaid managed care and Marketplace
  qualified health plans when their source crosswalks are available.
