"""Units: read a unit from a header or a cell, and convert concentrations to one target unit.

Everything is an explicit table, no unit library. Codes are UCUM (micro is ``u``, litre ``L``).
Mass concentrations convert by a fixed factor (1 ug/L = 1 ng/mL). Molar concentrations convert
through the molar mass of the compound, which must be in ``MOLAR_MASS``.
"""
from __future__ import annotations

import re

__all__ = ["UnitError", "MASS_UNITS", "MOLAR_UNITS", "MOLAR_MASS", "CONVERTIBLE", "canonical_unit",
           "split_unit_suffix", "convert", "factor"]

# ng/mL per 1 of the unit
MASS_UNITS = {"ng/mL": 1.0, "ug/L": 1.0, "ug/mL": 1000.0, "mg/L": 1000.0, "ng/L": 0.001, "pg/mL": 0.001}
# mol/L per 1 of the unit
MOLAR_UNITS = {"mol/L": 1.0, "mmol/L": 1e-3, "umol/L": 1e-6, "nmol/L": 1e-9, "pmol/L": 1e-12}
# g/mol, average masses from the ChEBI entries. The same values as
# plugins/pipeline_demo/datasets/vocab/pfas_chebi.tsv (verified there; a test compares the two).
MOLAR_MASS = {"pfoa": 414.06, "pfos": 500.13}
CONVERTIBLE = tuple(MASS_UNITS) + tuple(MOLAR_UNITS)
OTHER_UNITS = ("%", "kg/m2", "a", "1")

_EXTRA_ALIASES = {"mcg/l": "ug/L", "mcg/ml": "ug/mL"}


class UnitError(ValueError):
    pass


def _key(text):
    return re.sub(r"[^a-z0-9%]", "", str(text).lower().replace("µ", "u").replace("μ", "u"))


_ALIASES = {_key(u): u for u in (*MASS_UNITS, *MOLAR_UNITS, *OTHER_UNITS)}
_ALIASES.update({_key(k): v for k, v in _EXTRA_ALIASES.items()})
_SUFFIXES = sorted((k for k, u in _ALIASES.items() if u in CONVERTIBLE), key=len, reverse=True)


def canonical_unit(text):
    """The UCUM code for a unit written in a cell or a header ('ng/ml', 'µg/L', 'nmol/L'), or None."""
    return _ALIASES.get(_key(text)) if text is not None else None


def split_unit_suffix(header_key):
    """('pfoa', 'ng/mL') for 'pfoangml'; (header_key, None) when it does not end in a known unit."""
    for suffix in _SUFFIXES:
        if header_key.endswith(suffix) and len(header_key) > len(suffix):
            return header_key[: -len(suffix)], _ALIASES[suffix]
    return header_key, None


def _to_ng_per_ml(value, unit, mass):
    if unit in MASS_UNITS:
        return value * MASS_UNITS[unit]
    if unit in MOLAR_UNITS:
        if mass is None:
            raise UnitError(f"no molar mass for converting {unit}")
        return value * MOLAR_UNITS[unit] * mass * 1e6        # mol/L -> g/L -> ng/mL
    raise UnitError(f"cannot convert {unit}")


def _from_ng_per_ml(value, unit, mass):
    if unit in MASS_UNITS:
        return value / MASS_UNITS[unit]
    if unit in MOLAR_UNITS:
        if mass is None:
            raise UnitError(f"no molar mass for converting {unit}")
        return value / (MOLAR_UNITS[unit] * mass * 1e6)
    raise UnitError(f"cannot convert {unit}")


def convert(value, source, target, concept_key=None):
    """``value`` in ``source`` expressed in ``target``. ``concept_key`` picks the molar mass."""
    if source == target:
        return value
    mass = MOLAR_MASS.get(concept_key)
    return _from_ng_per_ml(_to_ng_per_ml(value, source, mass), target, mass)


def factor(source, target, concept_key=None):
    return convert(1.0, source, target, concept_key)
