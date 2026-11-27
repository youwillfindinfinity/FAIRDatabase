"""A defect found in AnonyBiome while planning the GDPR pages, and its fix.

A row with a missing quasi-identifier was left out of every group (pandas groupby drops NaN keys by default), so it was
never counted by k-anonymity and never removed by enforce_privacy.

Not changed, only documented: enforce_privacy compares the group size with a strict ``>`` the threshold, so "k_thresh=5"
keeps only groups of 6 or more (the existing /privacy page relies on that: its k is never set and defaults to 1, which
removes lone rows).
References to read (not asserted here): Sweeney 2002, "k-anonymity: a model for protecting privacy", Int J Uncertainty,
Fuzziness and Knowledge-Based Systems 10(5):557-570.
"""
import numpy as np
import pandas as pd

from AnonyBiome.anonymization.enforce_privacy import enforce_privacy
from AnonyBiome.anonymization.k_anonymity import k_anonymity_for_sensitive_attr
from AnonyBiome.anonymization.utils.helpers import compute_partition_by_ids


def frame_with_a_missing_quasi_identifier():
    return pd.DataFrame({"a": ["x"] * 5 + [None, "y"], "b": [1] * 7, "s": list("abcdefg")})


def test_a_row_with_a_missing_quasi_identifier_is_counted_as_its_own_group():
    df = frame_with_a_missing_quasi_identifier()
    groups = compute_partition_by_ids(df, ["a", "b"])
    assert sorted(len(g) for g in groups) == [1, 1, 5] and sum(len(g) for g in groups) == len(df)
    k = k_anonymity_for_sensitive_attr(df, ["a", "b"])
    assert int(k["k-anonymity"].sum()) == len(df)          # every row is in exactly one group
    assert int(k["k-anonymity"].min()) == 1                # and the lone row with a missing value shows up as k = 1


def test_enforce_privacy_now_removes_a_lone_row_with_a_missing_quasi_identifier():
    df = pd.DataFrame({"a": ["x"] * 5 + [None], "s": list("abcdef")})
    kept = enforce_privacy(df, ["a"], ["s"], t_thresh=1.0, k_thresh=1, l_thresh=-1.0)
    assert len(kept) == 5 and kept["a"].notna().all()


def test_k_thresh_means_groups_of_k_thresh_or_fewer_are_removed_and_the_default_removes_lone_rows():
    df = pd.DataFrame({"q": ["a"] * 6 + ["b"] * 5 + ["c"] * 2, "s": range(13)})
    kept = enforce_privacy(df, ["q"], ["s"], t_thresh=1.0, k_thresh=5, l_thresh=-1.0)
    assert sorted(kept["q"].unique()) == ["a"]               # the group of exactly 5 is removed: the historical meaning
    lone = pd.DataFrame({"q": ["a"] * 3 + ["b"], "s": range(4)})
    assert list(enforce_privacy(lone, ["q"], ["s"], t_thresh=1.0, l_thresh=-1.0)["q"]) == ["a"] * 3     # default k_thresh=1


def test_numeric_missing_values_are_handled_too():
    df = pd.DataFrame({"age": [30.0] * 5 + [np.nan], "s": list("abcdef")})
    assert sorted(len(g) for g in compute_partition_by_ids(df, ["age"])) == [1, 5]
