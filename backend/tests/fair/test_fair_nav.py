"""The sidebar entry of the FAIR pages (no database)."""
import pytest

from src.auth import decorators


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_the_sidebar_has_a_fair_entry_for_roles_that_may_use_it(ctx, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    html = ctx.get("/fair/").get_data(as_text=True)
    assert 'href="/fair/"' in html and 'data-bs-title="FAIR"' in html
