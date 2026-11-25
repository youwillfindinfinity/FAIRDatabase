"""The concept dictionary, without identifiers.

One entry per standard concept: what it is called, what kind of value it holds, its target unit
(a UCUM code), its plausible range and the column names that usually mean it. The external
identifiers (ChEBI, LOINC, UBERON, PATO, NCBI Taxonomy) are NOT written here: ``tools/build_concepts.py``
looks every one up online and writes them to ``data/concepts.tsv``. Never type an identifier by hand.

Fields
  key        short stable name, also the column name in a standardised dataset
  display    plain-language name shown to the user
  kind       analyte | measure | demographic | date | identifier | unit | taxon | specimen
  ontology   chebi | pato | loinc | uberon | ncbitaxon, or None for a local concept without an external id
  lookup     the exact label to look up in that ontology (LOINC: the exact long common name)
  value      number | sex_code | iso_date | text | id | none
  unit       UCUM code of the unit values are expressed in, or None
  min, max   plausible range (numbers, or ISO dates; "today" means the day the check runs), or None
  specimen   key of the specimen concept an analyte is measured in, or None
  aliases    column names (lower case, letters and digits only) that usually mean this concept
"""
from __future__ import annotations

SPECS = (
    dict(key="blood_serum", display="Blood serum", kind="specimen", ontology="uberon", lookup="blood serum",
         value="none", unit=None, min=None, max=None, specimen=None, aliases=()),
    dict(key="pfoa", display="PFOA concentration", kind="analyte", ontology="chebi",
         lookup="perfluorooctanoic acid", value="number", unit="ng/mL", min=0, max=5000, specimen="blood_serum",
         aliases=("pfoa", "pfoaserum", "pfoaconc", "pfoaconcentration", "perfluorooctanoicacid")),
    dict(key="pfos", display="PFOS concentration", kind="analyte", ontology="chebi",
         lookup="perfluorooctane-1-sulfonic acid", value="number", unit="ng/mL", min=0, max=5000,
         specimen="blood_serum",
         aliases=("pfos", "pfosserum", "pfosconc", "pfosconcentration", "perfluorooctanesulfonicacid")),
    dict(key="unit_column", display="Unit of the concentrations (a column of units)", kind="unit", ontology=None,
         lookup=None, value="text", unit=None, min=None, max=None, specimen=None,
         aliases=("concunit", "concentrationunit", "concentrationunits", "unit", "units")),
    dict(key="bmi", display="Body mass index", kind="measure", ontology="loinc",
         lookup="Body mass index (BMI) [Ratio]", value="number", unit="kg/m2", min=10, max=80, specimen=None,
         aliases=("bmi", "motherbmi", "bodymassindex")),
    dict(key="age_years", display="Age in years", kind="measure", ontology="pato", lookup="age", value="number",
         unit="a", min=0, max=120, specimen=None,
         aliases=("age", "ageyears", "patientage", "motherage", "leeftijd")),
    dict(key="sex", display="Sex", kind="demographic", ontology="pato", lookup="biological sex", value="sex_code",
         unit=None, min=None, max=None, specimen=None, aliases=("sex", "gender", "geslacht")),
    dict(key="hba1c", display="HbA1c", kind="measure", ontology="loinc",
         lookup="Hemoglobin A1c/Hemoglobin.total in Blood", value="number", unit="%", min=3, max=20, specimen=None,
         aliases=("hba1c", "hba1cpct", "hba1cpercent", "hemoglobina1c")),
    dict(key="birth_date", display="Date of birth", kind="date", ontology=None, lookup=None, value="iso_date",
         unit=None, min="1900-01-01", max="today", specimen=None,
         aliases=("birthdate", "dobmother", "motherbirthdate", "dob", "dateofbirth", "geboortedatum")),
    dict(key="delivery_date", display="Date of delivery", kind="date", ontology=None, lookup=None,
         value="iso_date", unit=None, min="1990-01-01", max="today", specimen=None,
         aliases=("deliverydate", "deliverydt", "datedelivery", "dateofdelivery")),
    dict(key="infant_shannon_12m", display="Infant gut Shannon index at 12 months", kind="measure",
         ontology=None, lookup=None, value="number", unit="1", min=0, max=8, specimen=None,
         aliases=("infantshannon12m", "shannon12m", "shannonindex12mo", "shannon12mo")),
    dict(key="patient_id", display="Patient number", kind="identifier", ontology=None, lookup=None, value="id",
         unit=None, min=None, max=None, specimen=None,
         aliases=("patientnr", "patientid", "patno", "patientnumber", "mrn", "pid")),
    dict(key="person_name", display="Person's name", kind="identifier", ontology=None, lookup=None,
         value="text", unit=None, min=None, max=None, specimen=None,
         aliases=("name", "mothername", "fullname", "voornaam", "achternaam", "naam")),
    dict(key="postcode", display="Postcode", kind="identifier", ontology=None, lookup=None, value="text",
         unit=None, min=None, max=None, specimen=None, aliases=("postcode", "zip", "zipcode", "postalcode")),
    dict(key="escherichia_coli", display="Escherichia coli abundance", kind="taxon", ontology="ncbitaxon",
         lookup="Escherichia coli", value="number", unit=None, min=0, max=None, specimen=None,
         aliases=("escherichiacoli", "ecoli")),
    dict(key="bifidobacterium_longum", display="Bifidobacterium longum abundance", kind="taxon",
         ontology="ncbitaxon", lookup="Bifidobacterium longum", value="number", unit=None, min=0, max=None,
         specimen=None, aliases=("bifidobacteriumlongum", "blongum")),
    dict(key="bacteroides_fragilis", display="Bacteroides fragilis abundance", kind="taxon",
         ontology="ncbitaxon", lookup="Bacteroides fragilis", value="number", unit=None, min=0, max=None,
         specimen=None, aliases=("bacteroidesfragilis", "bfragilis")),
)

KINDS = ("analyte", "measure", "demographic", "date", "identifier", "unit", "taxon", "specimen")
ONTOLOGIES = ("chebi", "pato", "loinc", "uberon", "ncbitaxon")
