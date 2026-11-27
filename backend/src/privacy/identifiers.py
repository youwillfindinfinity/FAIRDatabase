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


def _text(header) -> str:
    if isinstance(header, (bytes, bytearray)):
        return bytes(header).decode("utf-8", errors="replace")
    return str(header)


def _words(header) -> str:
    text = unicodedata.normalize("NFKD", _text(header))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return re.sub(r"[^A-Za-z0-9]+", " ", text).lower().strip()


_DIRECT = re.compile(
    r"\b(phone|telephone|telefoon\w*|tel|mobile|mobiel\w*|address|adres\w*|street|straat\w*|bsn|ssn|passport|"
    r"paspoort|mrn|iban|pid|burgerservicenummer)\b")
_QUASI = re.compile(
    r"\b(postcode\w*|post code|postal\w*|dob|yob|geboorte\w*|overlijden\w*|opname\w*|city|woonplaats|"
    r"plaats|municipality|gemeente|birth (date|day|year|month|place|dt)|date of birth|"
    r"death (date|dt)|date of death|delivery (date|dt)|admission date)\b")
# "sex_ratio" or "zip_file" are not flagged; sex/gender count only when the header is about a person.
_SEX_WORDS = {"sex", "gender", "geslacht", "patient", "mother", "father", "child", "infant", "baby"}
_SPECIAL = re.compile(
    r"\b(ethnic\w*|etnisch\w*|race|religion|religie|sexual|seksuele?|political|politiek|vakbond|union|"
    r"hiv|diagnos\w*|genetic|genotype|biometric\w*|disease|ziekte)\b")

# Matched against the header with all separators removed, so "dateofbirth", "last_name" and
# "LastName" are one form. Bare "name"/"mail" count only as a person's name or an e-mail address:
# "gene_name", "file_name" or "mail_flag" are not flagged.
_PERSON = (r"(person|first|last|full|given|family|sur|maiden|mother|father|child|patient|partner|middle|parent|"
           r"doctor|gp|physician|huisarts|arts)")
_ID_PREFIX = (r"(patient|pat|pt|subject|subj|participant|donor|record|study|user|case|dossier|hospital|"
              r"ziekenhuis|national|insurance|verzekerings|nhs|sofi)")
_DIRECT_COMPACT = re.compile(
    rf"^({_PERSON}{{0,2}}name|{_PERSON}naam|nameof{_PERSON}|naam|voornaam|achternaam|meisjesnaam|roepnaam|"
    rf"huisarts|{_PERSON}?initials|voorletters|e?mail(adres|address)?|"
    rf"{_ID_PREFIX}(id|nr|no|number|nummer|code)|sofinummer|"
    r"(telefoon|telephone|phone|mobiel|mobile|tel|gsm|fax)\d*(number|nummer|nr)?|ip(address|adres)?)$")
_QUASI_COMPACT = re.compile(
    r"^(dateofbirth|birthdate|birth|huisnummer|housenumber|zip|zipcode|yob|latitude|longitude|lat|lon|lng|"
    r"(visit|sampling|sample|discharge|admission|delivery|collection|opname|ontslag|surgery|operation)"
    r"(date|dt|datum))$")

# An age column is quasi-identifying only when the header is mainly an age ("age", "patient_age",
# "age_years"); "infant_age_days" or "age_at_sampling_days" are not flagged.
_AGE_WORDS = {"age", "leeftijd", "years", "year", "yrs", "at", "patient", "mother", "father", "child",
              "baseline", "diagnosis", "enrolment", "enrollment"}


def _is_sex(words: str) -> bool:
    tokens = words.split()
    return bool({"sex", "gender", "geslacht"} & set(tokens)) and all(t in _SEX_WORDS for t in tokens)


def _is_age(words: str) -> bool:
    tokens = words.split()
    return bool({"age", "leeftijd"} & set(tokens)) and all(t in _AGE_WORDS for t in tokens)


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_POSTCODE_RE = re.compile(r"^\d{4}\s?([A-Za-z]{2})$")
# a number followed by a unit ("1000bp", "2000 ng") is a measurement, not a postcode
_UNITS = {"bp", "kb", "mb", "gb", "tb", "ng", "mg", "kg", "ug", "pg", "ml", "ul", "dl", "mm", "cm", "nm",
          "km", "kd", "mol"}


class _Postcode:
    @staticmethod
    def match(value) -> bool:
        m = _POSTCODE_RE.match(value)
        return bool(m) and m.group(1).lower() not in _UNITS


_POSTCODE = _Postcode()
_YEAR = r"(19\d\d|20\d\d|2100)"
_DATE = re.compile(
    rf"^(\d{{1,2}}[-/. ]\d{{1,2}}[-/. ]{_YEAR}|\d{{4}}[-/.]\d{{1,2}}[-/.]\d{{1,2}}|\d{{1,2}} [A-Za-z]{{3}} {_YEAR})"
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
        elif _QUASI.search(words) or _QUASI_COMPACT.match(compact) or _is_age(words) or _is_sex(words):
            hit = ("quasi", "the header can identify someone in combination with other columns")
        elif _share(values, _POSTCODE):
            hit = ("quasi", "the values look like postcodes")
        elif _share(values, _DATE):
            hit = ("quasi", "the values look like dates")
        else:
            continue
        hits.append(IdentifierHit(_text(header), hit[0], hit[1]))
    return hits
