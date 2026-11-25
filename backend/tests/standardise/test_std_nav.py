"""The sidebar entry of the standardise pages (no database)."""
import pytest

from src.auth import decorators
from src.standardise import store


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_the_sidebar_has_a_standardise_entry_for_roles_that_may_use_it(ctx, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    monkeypatch.setattr(store, "list_datasets", lambda cur, user: [])
    html = ctx.get("/standardise/").get_data(as_text=True)
    assert 'href="/standardise/"' in html and 'data-bs-title="Standardise"' in html
