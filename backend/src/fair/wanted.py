"""Which licences and which principle ids the platform uses. Facts about them come from the vendored files."""

FAIR_IDS = ("F1", "F2", "F3", "F4", "A1", "A1.1", "A1.2", "A2", "I1", "I2", "I3", "R1", "R1.1", "R1.2", "R1.3")

# SPDX identifiers offered for open data (the subset is checked against the SPDX list by the builder).
LICENCES = ("CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "CC-BY-NC-4.0", "ODbL-1.0", "ODC-By-1.0", "PDDL-1.0")

# schema.org types and properties the JSON-LD description writes; the builder verifies each against the vocabulary.
JSONLD_USED = {
    "Dataset": ("name", "description", "identifier", "url", "keywords", "creator", "publisher", "datePublished",
                "license", "isAccessibleForFree", "conditionsOfAccess", "variableMeasured", "funder", "inLanguage"),
    "Person": ("name", "sameAs", "affiliation"),
    "Organization": ("name",),
    "PropertyValue": ("name", "propertyID", "unitText"),
}

# What the DataCite export relies on in the schema; the builder verifies each (kind, value) against the XSD.
DATACITE_NEEDED = (
    ("mandatory", "identifier"), ("mandatory", "creators"), ("mandatory", "titles"), ("mandatory", "publisher"),
    ("mandatory", "publicationYear"), ("mandatory", "resourceType"),
    ("resource_child", "subjects"), ("resource_child", "descriptions"), ("resource_child", "rightsList"),
    ("resource_child", "relatedIdentifiers"), ("resource_child", "fundingReferences"), ("resource_child", "language"),
    ("element", "creator"), ("element", "creatorName"), ("element", "nameIdentifier"), ("element", "affiliation"),
    ("element", "title"), ("element", "subject"), ("element", "description"), ("element", "rights"),
    ("element", "relatedIdentifier"), ("element", "fundingReference"), ("element", "funderName"),
    ("element", "awardNumber"),
    ("attribute", "identifierType"), ("attribute", "nameIdentifierScheme"), ("attribute", "schemeURI"),
    ("attribute", "resourceTypeGeneral"), ("attribute", "descriptionType"), ("attribute", "rightsURI"),
    ("attribute", "rightsIdentifier"), ("attribute", "rightsIdentifierScheme"),
    ("attribute", "relatedIdentifierType"), ("attribute", "relationType"),
    ("enum:resourceType", "Dataset"), ("enum:descriptionType", "Abstract"), ("enum:descriptionType", "Other"),
    ("enum:relatedIdentifierType", "URL"), ("enum:relationType", "IsDerivedFrom"),
)
