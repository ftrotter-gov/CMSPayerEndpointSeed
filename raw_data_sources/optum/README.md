# UnitedHealthcare FHIR addresses by payer and plan

The generator builds 22 local drafts in the
[well-known payer index format](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/WellKnownFileFormat.md).
Start with `working_data/United/README.md` after [rebuilding](#rebuild-the-local-review).
It links to the full payer files with proposed routes. United still needs to
confirm which FHIR addresses serve which plans.

[UnitedHealthcare's FHIR documentation](https://www.uhc.com/legal/interoperability-apis) is the starting point.
The prior authorization link there currently opens Provider Access. Use the
[direct prior authorization guide](https://developer.optum.com/apis/optumreal-medical/real-prior-authorization/guides/real-prior-authorization-technical-reference#base-urls-and-path-params) for authorization.

## Which address does a client use?

| Service | Where to read the instructions | Treatment in the local review files |
| --- | --- | --- |
| Patient access | [Patient Access and Provider Directory](https://www.uhc.com/legal/interoperability-apis/patient-access-api) | Keep United's submitted CARIN Blue Button base. |
| Provider directory | [Public access](https://www.uhc.com/legal/interoperability-apis/patient-access-api#:~:text=https%3A%2F%2Fflex.optum.com%2Ffhirpublic%2FR4%2F) | Keep the public Plan-Net address and the submitted sandbox address. |
| Exchange with another payer | [UHC payer-to-payer endpoints](https://www.uhc.com/legal/interoperability-apis/payer-to-payer-api#:~:text=UHC%20payer%2Dto%2Dpayer%20endpoints) | Advertise single-member and bulk exchange separately at the same FHIR base. |
| Provider Access | [Base URL and step 2](https://developer.optum.com/apis/optumreal-medical/real-provider-access/guides/real-provider-access-technical-reference#step1a-token-generation-and-base-url-info) and [member match](https://developer.optum.com/apis/optumreal-medical/real-provider-access/reference/post-oihub-fhirprovideraccess-v1-r4-payerid-lob-group-provider-member-match) | Generate an address for each Provider Access ID. Keep plan assignment separate. |
| Prior authorization | [Base URLs and path parameters](https://developer.optum.com/apis/optumreal-medical/real-prior-authorization/guides/real-prior-authorization-technical-reference#base-urls-and-path-params), [forms](https://developer.optum.com/apis/optumreal-medical/real-prior-authorization/reference/post-oihub-fhirpriorauth-v1-fhirpa-r4-payerid-lob-questionnaire-questionnaire-package) and [submission](https://developer.optum.com/apis/optumreal-medical/real-prior-authorization/reference/post-oihub-fhirpriorauth-v1-fhirpa-r4-payerid-lob-claim-submit) | Generate DTR and PAS addresses by payer ID. Group proposed addresses by the plans with matching ID evidence. |

### What the payer ID means

Both Optum guides point to [supported payer IDs](https://developer.optum.com/guides/optumreal-medical/supported-payer-ids-by-api-capability).
The payer ID goes in the first slot after `R4/`. The next slot is `lob`.
The API's payer ID is distinct from the EIN, FPI and CMS contract number.
The directory's insurance market, such as Medicare Advantage, does not
establish the value of `lob`.

The [Provider Access specification](https://developer.optum.com/api/spec/optumreal-medical/real-provider-access/download)
and [Prior Authorization specification](https://developer.optum.com/api/spec/optumreal-medical/real-prior-authorization/download)
require both path values. In this physical health exercise, substitute the
payer ID and lowercase `ph` in the URL. Keep the submitted
[service key and version](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/FederatedPayerIdentifierSpecification.md#82-key-grammar)
unchanged. For example, the production entries for ID `87726` are

```json
{
  "davinci_pdex_provider_endpoint#1.1": "https://apigw.optum.com/oihub/fhirprovideraccess/v1/R4/87726/ph/",
  "davinci_dtr_qpackage_endpoint#1.2": "https://apigw.optum.com/oihub/fhirpriorauth/v1/fhirpa/R4/87726/ph/",
  "davinci_pas_submission_endpoint#1.2": "https://apigw.optum.com/oihub/fhirpriorauth/v1/fhirpa/R4/87726/ph/"
}
```

In the full UnitedHealthcare Insurance Company index, look for the first
`plan_groups` entry. It pairs the proposed production and sandbox addresses
with plan `H2385-3-0`. The other 92 plans inherit only the shared addresses.
The Provider Access example retains United's submitted key for review. See the
[current PDex catalog mapping](https://github.com/ftrotter-gov/npd_endpoint_types/blob/main/PayerEndpointMigration.md#which-code-to-use)
for the distinction between individual and bulk access.

### Which identifiers have plan evidence?

[United's medical claims list](https://www.uhcprovider.com/content/dam/provider/docs/public/resources/edi/Payer-List-UHC-Affiliates-Strategic-Alliances.pdf#page=1)
includes all four IDs below. The generator matches the contract, plan and
segment from a card or provider guide to the submitted plan, then verifies
the owning FPI. The table describes proposed FHIR routes. A claims match
alone cannot establish FHIR coverage.

| Payer ID | Source | Submitted plans matched | Proposed services |
| --- | --- | ---: | --- |
| `87726` | [Indiana PathWays sample card, page 13](https://www.in.gov/medicaid/providers/files/IHCP-Works-2025-UHC-Nursing-Facility.pdf#page=13) | 1 | Provider Access, DTR and PAS |
| `03432` | [Arizona sample cards, page 2](https://www.uhcprovider.com/content/dam/provider/docs/public/commplan/az/references/AZ-UHCCP-Member-ID-Card-Samples.pdf#page=2) | 2 | DTR and PAS |
| `65088` | [Preferred Care Partners guide, page 1](https://www.mypreferredprovider.com/media/le0ffu22/y0066_pcp00081_251218_c_2026-pcp-qrg_primary.pdf#page=1) | 9 | DTR and PAS |
| `78857` | [Preferred Care Network guide, page 1](https://www.mypreferredprovider.com/media/5kvpzppn/y0066_pcn00090_251218_c_2026-pcn-qrg_specialist.pdf#page=1) | 3 | DTR and PAS |

[Sample cards](sample_cards.csv) and [Florida guides](florida_claims.csv)
record the original evidence and normalized plan numbers. Some plan names
have changed since the cards were printed. The index retains United's
submitted plan names, identifiers and UUIDs. The four claims IDs use the
generic `x12_payer_id` crosswalk because the claims list does not identify
a specific assigning clearinghouse. Each points to the submitted EIN-based FPI.

`route_review.csv` tracks all 87 displayed identifiers. The other 83 await a
plan match. The files under `by_payer_id/` are intermediate URL fragments
for checking the path substitutions. A new workbook ID alone does not
establish a new legal entity, line of business or FPI.

### Shared addresses

United's [submission](https://github.com/ftrotter-gov/CMSPayerEndpointSeed/commit/2eb12d32cef60cebcbf88c3262a51c519b8a1130)
already separates 22 payers. Each file retains its EIN-based FPI, CMS contracts,
plan identifiers and plan UUIDs. The [payer exchange guide](https://www.uhc.com/legal/interoperability-apis/payer-to-payer-api)
lists patient matching and patient export, plus group matching and Da Vinci
export. The drafts split the submitted PDex 2.1 payer key into the two
[current service keys](https://github.com/ftrotter-gov/npd_endpoint_types/blob/main/endpoint_types.json#L52-L61).
Both use the submitted production address `https://flex.optum.com/fhir/R4/`.
The guide supplies the sandbox host for `https://test.flex-nonprod.optum.com/fhir/R4/`.

The drafts retain the Flex developer links and use [United's general contact page](https://www.uhc.com/contact-us)
where the submission had a missing payer website. Missing plan websites
are omitted. The shared endpoints apply to listed plans. Proposed routes
and the Optum signup link appear only in the relevant plan groups. Both
unlisted plan key lists are empty. Search terms shared with the payer
remain on the FPI.

## Identifiers and business lines

- [FHIR payer IDs](fhir_payer_ids.csv) records the ID, label and source row
  from the two relevant tabs of [Optum's workbook](https://dev.documents.real-payer-np.optum.com/Optum%20Real%20Payer%20List%20by%20API.xlsx), version 10.
  This review includes the 15 United IDs and the two physical health IDs
  from Prior Auth, plus the 77 Provider Access rows. The selected 94 rows
  contain 87 distinct displayed ID strings.
  Import the ID column as text. Excel displays Oxford as `06111` on one
  sheet and `6111` on the other. No aliases are collapsed. These rows
  supply identifiers only.
- [Payer markets](payer_markets.csv) lists each master FPI, EIN, submitted
  scope, contracts and plan count. The 2024 columns list states with positive
  annual individual, small-group or large-group member months in the
  [CMS medical loss ratio data](https://www.cms.gov/marketplace/resources/data/medical-loss-ratio-data-systems-resources), matched by EIN.
  [Company sources](company_sources.csv) records separate Marketplace
  disclosures and the specific Medicaid evidence by legal name. A blank
  means no evidence in the reviewed sources. A historical filing or an
  award notice does not confirm current coverage or API routing.
- Four plan numbers from the Florida guides fall outside the submission.
  They remain in the evidence table only (`H1045-064-000`, `H5420-006-000`,
  `H5420-015-000` and `H5420-016-000`).

## Rebuild the local review

Run from the repository root with Python 3.10 or later. The script checks
the source file hashes before reading the data. It regenerates the two
derived CSVs here and writes the separate JSON drafts and complete plan
inventory under the ignored `working_data/United/` folder. It leaves
`payer_index_files/` untouched.

```bash
mkdir -p working_data
curl -fLsS 'https://dev.documents.real-payer-np.optum.com/Optum%20Real%20Payer%20List%20by%20API.xlsx' \
  -o 'working_data/Optum Real Payer List by API.xlsx'
curl -fLsS 'https://www.cms.gov/files/zip/mlr-public-use-file-2024.zip' \
  -o working_data/cms-mlr-2024.zip
FPI_REFERENCE_DATA_DIR="$PWD/../FederatedPayerIdentifier/reference_data" \
  python3 raw_data_sources/optum/build_review.py
```

The command uses the adjacent [FPI reference data](https://github.com/ftrotter-gov/FederatedPayerIdentifier/tree/beb1c5b84917f09d30b9b198947f572ed2aa3ef5/reference_data).
If the workbook changes, review its sheet order, cell formats and payer
ID rows before updating the hash. The checks cover all 22 FPIs, 60 contracts
and 925 submitted plans.
