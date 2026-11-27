"""The sidebar entry of the GDPR pages (no database)."""
import pytest

from src.auth import decorators


@pytest.mark.parametrize("role", ["admin", "curator", "tester"])
def test_the_sidebar_has_a_gdpr_entry_for_roles_that_may_use_it(ctx, monkeypatch, role):
    monkeypatch.setattr(decorators, "_load_role", lambda uid: role)
    html = ctx.get("/gdpr/").get_data(as_text=True)
    assert 'href="/gdpr/"' in html and 'data-bs-title="GDPR"' in html and 'href="/fair/"' in html
