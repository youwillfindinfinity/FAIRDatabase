"""The existing differential-privacy page: the epsilon comes from the form, the text is honest, the action is audited."""
import os
import secrets
import uuid

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(32))

import app as app_module
from src.auth import decorators
from src.privacy import form, helpers

USER = str(uuid.uuid4())


@pytest.fixture
def page(monkeypatch):
    app = app_module.create_app()
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)

    class DB:
        commits = 0
        def commit(self): DB.commits += 1
        def rollback(self): pass
        def close(self): pass
    monkeypatch.setattr(app_module, "get_db", lambda *a, **k: DB())
    monkeypatch.setattr(decorators, "_load_role", lambda uid: "curator")
    df = pd.DataFrame({"sex": ["m", "f"] * 20, "age": list(range(40)), "bmi": np.linspace(18, 35, 40)})
    saved, audited, seen = [], [], []
    monkeypatch.setattr(form.DifferentialPrivacyHandler, "_load_dataframe", lambda self: df)
    monkeypatch.setattr(form.DifferentialPrivacyHandler, "_save_dataframe", lambda self, d: saved.append(d))
    monkeypatch.setattr(form.audit, "record", lambda resource, actor, action, before=None, after=None: audited.append((resource, actor, after)))
    real = form.add_noise_to_df
    monkeypatch.setattr(form, "add_noise_to_df", lambda *a, **k: seen.append((a[3], k)) or real(*a, **k))
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"], s["email"] = USER, "c@test.com"
        s["quasi_identifiers"], s["sensitive_attributes"] = [], []
    c.saved, c.audited, c.seen, c.db = saved, audited, seen, DB
    return c


DATA = {"categorical_columns": ["sex"], "numerical_columns": ["age", "bmi"]}


def test_the_page_has_a_slider_and_the_noise_diagram_against_epsilon_in_black_on_white(page):
    html = page.get("/privacy/differential_privacy").get_data(as_text=True)
    assert 'type="range"' in html and 'min="0.1"' in html and 'max="10"' in html and 'name="epsilon"' in html
    assert 'class="gd-noise"' in html and 'data-fixed="yes"' in html and 'data-n="1"' in html and 'data-form="privacyForm"' in html
    assert "as a share of the column" in html and "window.GD" in html and "color:#111" in html and "/gdpr/" in html
    assert "<table" not in html.split('class="gd-noise"')[1].split("</svg>")[0]            # the same SVG diagram as the dataset page


def test_without_an_epsilon_in_the_form_the_old_value_2_is_used(page):
    assert page.post("/privacy/differential_privacy", data=DATA).status_code == 200
    assert page.seen[0][0] == 2.0 and len(page.saved) == 1


def test_the_chosen_epsilon_is_used_audited_with_counts_only_and_committed(page):
    r = page.post("/privacy/differential_privacy", data={**DATA, "epsilon": "0.5"})
    html = r.get_data(as_text=True)
    assert page.seen[0][0] == 0.5
    assert page.audited == [("gdpr_noise_file", USER, {"epsilon": 0.5, "categorical_columns": 1, "numerical_columns": 2,
                                                        "range_from_data": True})]
    assert page.db.commits == 1
    assert "ε = 0.5" in html and "1.5" in html and "not a certificate of GDPR compliance" in html and "is now GDPR-compliant" not in html


@pytest.mark.parametrize("bad", ["0", "-1", "11", "nan", "inf", "abc"])
def test_a_bad_epsilon_changes_nothing_and_says_so(page, bad):
    r = page.post("/privacy/differential_privacy", data={**DATA, "epsilon": bad})
    assert "Epsilon must be a number between 0.1 and 10" in r.get_data(as_text=True)
    assert not page.saved and not page.audited and not page.seen


def test_bounds_make_the_sensitivity_public_and_clip_the_values():
    df = pd.DataFrame({"x": [0.0, 50.0, 1000.0, -20.0]})
    np.random.seed(3)
    out = helpers.add_noise_to_df(df, [], ["x"], 1000.0, bounds={"x": (0.0, 100.0)})
    assert out["x"].max() < 150 and out["x"].min() > -50             # clipped to [0, 100] then a little noise (scale 0.1)
    legacy = helpers.add_noise_to_df(df, [], ["x"], 1000.0)          # no bounds: the data's own range, as before
    assert abs(legacy["x"].iloc[2] - 1000.0) < 20


def test_the_old_behaviour_without_bounds_is_documented_as_not_formally_private():
    assert "NOT differentially private" in helpers.add_noise_to_df.__doc__ and "ε" not in helpers.add_noise_to_df.__doc__


def test_the_existing_privacy_page_is_unchanged_it_still_removes_groups_of_k_or_fewer():
    """/privacy has no k input (``k_threshold`` is never set, default 1): it must keep removing lone rows, as at HEAD."""
    from src.privacy.form import PrivacyProcessingHandler
    handler = PrivacyProcessingHandler.__new__(PrivacyProcessingHandler)
    df = pd.DataFrame({"q": ["a"] * 6 + ["b"] * 5 + ["c"] * 1, "s": range(12)})
    kept = handler._apply_privacy_enforcement(df, ["q"], ["s"], 1.0, 1, -1.0)
    assert sorted(kept["q"].unique()) == ["a", "b"]                 # the lone row goes (k > 1)
    kept5 = handler._apply_privacy_enforcement(df, ["q"], ["s"], 1.0, 5, -1.0)
    assert sorted(kept5["q"].unique()) == ["a"]                     # strict ">": a group of exactly 5 goes too


def test_the_page_also_has_the_text_table_with_the_error_as_a_share_of_the_range(page):
    import re
    from src.privacy import dp
    html = page.get("/privacy/differential_privacy").get_data(as_text=True)
    table = re.search(r'<table class="gd-noise-table".*?</table>', html, re.S).group(0)
    rows = re.findall(r"<tr><td>ε = ([\d.]+)</td><td>([\d.e+-]+)</td></tr>", table)
    assert [e for e, _ in rows] == ["0.1", "0.2", "0.5", "1", "2", "3", "5", "7", "10"]
    for e, v in rows:
        assert float(v) == pytest.approx(dp.expected_error(1, 0, 1, float(e)), rel=1e-3)


def test_a_noisy_file_is_never_saved_without_its_audit_row(page, monkeypatch):
    def refuse(*a, **k):
        raise RuntimeError("audit store down")
    monkeypatch.setattr(form.audit, "record", refuse)
    page.post("/privacy/differential_privacy", data={**DATA, "epsilon": "0.5"})
    assert page.saved == []                                      # the audit comes first: no row, no saved file


def test_the_audit_row_is_written_and_committed_before_the_noisy_file_is_saved(page, monkeypatch):
    order = []
    monkeypatch.setattr(form.audit, "record", lambda *a, **k: order.append("audit"))
    monkeypatch.setattr(page.db, "commit", lambda self=None: order.append("commit"), raising=False)
    monkeypatch.setattr(form.DifferentialPrivacyHandler, "_save_dataframe", lambda self, d: order.append("save"))
    page.post("/privacy/differential_privacy", data={**DATA, "epsilon": "0.5"})
    assert order == ["audit", "commit", "save"]
