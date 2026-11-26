# Third-party material in the reference data

The four `.tsv` files in this folder are written by `../tools/build_sources.py`. Each is a **reformatted extract** of
a public source: identifiers, names, property names or short principle texts only, in tab-separated form. The source
line in each file header gives the exact address and the date it was fetched.

## Wilkinson et al. 2016, the FAIR Guiding Principles (`fair_principles.tsv`)

- Source: Europe PMC full text of Wilkinson, M. D. et al. The FAIR Guiding Principles for scientific data management
  and stewardship. Sci Data 3:160018 (2016). doi:10.1038/sdata.2016.18, box "The FAIR Guiding Principles".
  https://www.ebi.ac.uk/europepmc/webservices/rest/PMC4792175/fullTextXML
- Fetched 2026-11-26.
- Licence: CC BY 4.0, https://creativecommons.org/licenses/by/4.0/ (stated in the article's licence element).
- Copyright © 2016, Macmillan Publishers Limited.
- Changes: the 15 sub-principle texts only; whitespace normalised (adapted).

## schema.org (`schemaorg.tsv`)

- Source: https://schema.org/version/latest/schemaorg-current-https.jsonld (the file records no version number).
- Fetched 2026-11-26.
- Licence: CC BY-SA 3.0, per https://schema.org/docs/terms.html.
- Reformatted extract: 21 (type, property) pairs, checked by the builder against the vocabulary. The extract is
  shared under the same licence (CC BY-SA 3.0).

## DataCite Metadata Schema 4.7 (`datacite.tsv`)

- Source: https://schema.datacite.org/meta/kernel-4.7/ (`metadata.xsd` and `include/*.xsd`).
- Version 4.7, fetched 2026-11-26.
- Licence: CC BY 4.0, per https://datacite-metadata-schema.readthedocs.io/en/4.7/
  (https://creativecommons.org/licenses/by/4.0/).
- Cite: DataCite Metadata Working Group (2026). DataCite Metadata Schema, v4.7. https://doi.org/10.14454/qdd3-ps68
- Reformatted extract: version, namespace, element, attribute and controlled-list names, one per row.

## SPDX License List 3.29.0 (`licences.tsv`)

- Source: https://spdx.org/licenses/licenses.json, SPDX License List 3.29.0, fetched 2026-11-26.
- © SPDX Workgroup, a Linux Foundation project. 7 identifiers and names; reformatted extract.
- The licence terms of the list data are not yet confirmed (to be checked with SPDX).
