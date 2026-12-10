# CMS Payer Endpoint Seed

This is the github repo where CMS is developing the data that will be published in the Preview Edition of the [National Provider Directory](https://directory.cms.gov). 

Please contact Fred Trotter through the [CMS Health Tech Ecosystem](https://www.cms.gov/initiatives/health-technology-ecosystem/overview) for access.

The initial version of this repo is a port from the same functionality previously stored in the [Federated Payer Identifier](https://github.com/ftrotter-gov/FederatedPayerIdentifier) repo.

## Understanding the data format

The .well-known file format used to model payer data in this model is intended to be compatible with the data structures defined for Payers, Plans, Networks and Endpoints in the [FAST FHIR NDH IG Standard](https://build.fhir.org/ig/HL7/fhir-us-ndh/en/resourceRelationship.html). 

It is enough data to programatically route from a health insurance card (physicial or digital) to the correct Payer Endpoints associated with those cards.

Please read about the [.well-known data format on the FederatedPayerIdentfier repo](https://github.com/ftrotter-gov/FederatedPayerIdentifier/blob/main/WellKnownFileFormat.md).


## Correcting Payer Data

To request a correction to the payer data in this repository — whether or not
you are the payer in question — see [DataCorrections.md](DataCorrections.md).
It covers both pull request templates and how to submit one.

For National Provider Directory data that is not payer data and is not in this
repository, use the **Feedback** button on
[directory.cms.gov](https://directory.cms.gov) instead.




## Contents

See [Contents.md](Contents.md) for what lives where in this repository — the
data files, the tools, the generated reports, and the supporting documentation.

## Reference data

This repository does **not** keep its own copy of the payer identifier
reference data; it is read at runtime from the Federated Payer Identifier
repository. See [ReferenceData.md](ReferenceData.md) for where that data comes
from, how to work offline, and the normative specification documents.

## Running the tools

The tools are standard-library-only Python 3 and have no third-party
dependencies. See [RunSeed.md](RunSeed.md) for how to run the tests,
regenerate the seed files, and regenerate the reports.


## Policies

### Open Source Policy

We adhere to the [CMS Open Source Policy](https://github.com/CMSGov/cms-open-source-policy). If you have any questions, just [shoot us an email](mailto:opensource@cms.hhs.gov).

### Security and Responsible Disclosure Policy

_Submit a vulnerability:_ Vulnerability reports can be submitted through [Bugcrowd](https://bugcrowd.com/cms-vdp). Reports may be submitted anonymously. If you share contact information, we will acknowledge receipt of your report within 3 business days.


### Public domain

This project is in the public domain within the United States, and copyright and related rights in the work worldwide are waived through the [CC0 1.0 Universal public domain dedication](https://creativecommons.org/publicdomain/zero/1.0/) as indicated in [LICENSE](LICENSE).

All contributions to this project will be released under the CC0 dedication. By submitting a pull request or issue, you are agreeing to comply with this waiver of copyright interest.

## Notes

### NPD Endpoint Feedback API

The NPD Endpoint Feedback API proposal that used to live in this repository has
been migrated to its own repository:
[NPD_EndpointFeedbackAPI](https://github.com/ftrotter-gov/NPD_EndpointFeedbackAPI).
Please file issues and pull requests about that API there.
