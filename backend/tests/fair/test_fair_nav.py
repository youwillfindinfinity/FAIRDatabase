"""The sidebar entry of the FAIR pages (no database)."""
import pytest

from src.auth import decorators


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_the_sidebar_has_a_fair_entry_for_roles_that_may_use_it(ctx, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    html = ctx.get("/fair/").get_data(as_text=True)
    assert 'href="/fair/"' in html and 'data-bs-title="FAIR"' in html


def test_the_fair_and_standardise_sidebar_items_are_active_on_their_own_pages(ctx):
    html = ctx.get("/fair/").get_data(as_text=True)
    assert 'class="nav-link active" href="/fair/"' in html
    assert 'class="nav-link active" href="/standardise/"' not in html
