"""Find columns that can identify people, from their headers (English and Dutch) and their values.

kinds: ``direct`` (identifies on its own: names, e-mail, phone, address, national and patient
numbers), ``quasi`` (identifies in combination: postcode, dates, age, sex, place), ``special``
(GDPR article 9 categories: health, ethnicity, religion, genetics, ...). The value rules look at
a sample of rows; a rule needs at least 80% of the non-empty values to match. One hit per column,
the strongest kind wins (direct, then special, then quasi). Never returns values.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

__all__ = ["IdentifierHit", "detect_identifier_columns"]

SAMPLE = 200
SHARE = 0.8


@dataclass(frozen=True)
class IdentifierHit:
    column: str
    kind: str       # "direct" | "quasi" | "special"
    reason: str


def _words(header) -> str:
    text = unicodedata.normalize("NFKD", str(header))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return re.sub(r"[^A-Za-z0-9]+", " ", text).lower().strip()


_DIRECT = re.compile(
    r"\b(phone|telephone|telefoon\w*|tel|mobile|mobiel\w*|address|adres\w*|street|straat\w*|bsn|ssn|passport|"
    r"paspoort|mrn|iban|pid|burgerservicenummer)\b")
_QUASI = re.compile(
    r"\b(postcode\w*|post code|postal\w*|zip\w*|birth\w*|dob|geboorte\w*|death|overlijden\w*|"
    r"delivery (date|dt)|admission date|opname\w*|gender|sex|geslacht|city|woonplaats|"
    r"plaats|municipality|gemeente)\b")
_SPECIAL = re.compile(
    r"\b(ethnic\w*|etnisch\w*|race|religion|religie|sexual|seksuele?|political|politiek|vakbond|union|"
    r"hiv|diagnos\w*|genetic|genotype|biometric\w*|disease|ziekte)\b")

# Matched against the header with all separators removed, so "dateofbirth", "last_name" and
# "LastName" are one form. Bare "name"/"mail" count only as a person's name or an e-mail address:
# "gene_name", "file_name" or "mail_flag" are not flagged.
_PERSON = r"(first|last|full|given|family|sur|maiden|mother|father|child|patient|partner)"
_DIRECT_COMPACT = re.compile(
    rf"^({_PERSON}{{0,2}}name|naam|voornaam|achternaam|meisjesnaam|roepnaam|e?mail(adres|address)?|"
    r"(patient|pat|subject)(id|nr|no|number|nummer|code)|(telefoon|telephone|phone|mobiel|mobile)"
    r"(number|nummer|nr)?)$")
_QUASI_COMPACT = re.compile(r"^(dateofbirth|birthdate|huisnummer|housenumber)$")

# An age column is quasi-identifying only when the header is mainly an age ("age", "patient_age",
# "age_years"); "infant_age_days" or "age_at_sampling_days" are not flagged.
_AGE_WORDS = {"age", "leeftijd", "years", "year", "yrs", "at", "patient", "mother", "father", "child",
              "baseline", "diagnosis", "enrolment", "enrollment"}


def _is_age(words: str) -> bool:
    tokens = words.split()
    return bool({"age", "leeftijd"} & set(tokens)) and all(t in _AGE_WORDS for t in tokens)


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_POSTCODE = re.compile(r"^\d{4}\s?[A-Za-z]{2}$")
_DATE = re.compile(
    r"^(\d{1,2}[-/. ]\d{1,2}[-/. ]\d{2,4}|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2} [A-Za-z]{3} \d{4})"
    r"([T ]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


def _share(values, pattern) -> bool:
    values = [str(v).strip() for v in values if v is not None and str(v).strip()]
    return len(values) > 0 and sum(bool(pattern.match(v)) for v in values) / len(values) >= SHARE


def detect_identifier_columns(headers, sample_rows) -> list:
    rows = list(sample_rows)[:SAMPLE]
    hits = []
    for i, header in enumerate(headers):
        words = _words(header)
        values = [r[i] for r in rows if i < len(r)]
        compact = words.replace(" ", "")
        if _DIRECT.search(words) or _DIRECT_COMPACT.match(compact):
            hit = ("direct", "the header looks like a name, contact detail or ID number")
        elif _share(values, _EMAIL):
            hit = ("direct", "the values look like e-mail addresses")
        elif _SPECIAL.search(words):
            hit = ("special", "the header names a sensitive category (GDPR article 9)")
        elif _QUASI.search(words) or _QUASI_COMPACT.match(compact) or _is_age(words):
            hit = ("quasi", "the header can identify someone in combination with other columns")
        elif _share(values, _POSTCODE):
            hit = ("quasi", "the values look like postcodes")
        elif _share(values, _DATE):
            hit = ("quasi", "the values look like dates")
        else:
            continue
        hits.append(IdentifierHit(str(header), hit[0], hit[1]))
    return hits
