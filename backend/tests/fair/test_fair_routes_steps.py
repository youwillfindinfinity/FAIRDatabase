"""The FAIR pages with stubs, part 2: score, identifier, landing page, exports, erasure (no database)."""
import pytest

from plugins.pipeline_demo.catalogue import check_technical
from src.auth import guest as guest_module
from src.fair import routes as fair_routes, store
from fair_helpers import IDENT, VALID_FORM, flashed

# ---- score and identifier ---------------------------------------------------------------------------------------

def test_the_score_page_shows_all_fifteen_checks_with_hints_and_calls_itself_a_self_assessment(ctx):
    ctx.post("/fair/7/describe", data=VALID_FORM)
    html = ctx.get("/fair/7/score").get_data(as_text=True)
    assert "self-assessment" in html and "not a certification" in html
    for p in ("F1", "F2", "F3", "F4", "A1", "A1.1", "A1.2", "A2", "I1", "I2", "I3", "R1", "R1.1", "R1.2", "R1.3"):
        assert f"<strong>{p}</strong>" in html
    assert "(meta)data are assigned a globally unique and persistent identifier" in html
    for hook in ("fair-score-table", "fair-run-check", "fair-mint"):
        assert f'data-guide="{hook}"' in html
    assert "color:#111" in html and "Wilkinson et al. 2016" in html


def test_recording_computes_the_score_on_the_server_ignores_the_client_and_emits_an_int(ctx, events):
    ctx.post("/fair/7/describe", data=VALID_FORM)
    events.clear()
    r = ctx.post("/fair/7/score", data={"score": "100", "dataset_id": "8"})
    assert r.status_code == 302 and ctx.db.commits == 2
    recorded = ctx.state["scores"][0]
    assert recorded.score < 100
    ev = next(e for e in events if e.event == "fair.score_computed")
    assert ev.technical == {"dataset_id": 7, "score": recorded.score} and type(ev.technical["score"]) is int
    assert check_technical(ev.event, ev.technical) == []


def test_minting_needs_a_licence_or_access_choice_first(ctx, events):
    r = ctx.post("/fair/7/identifier")
    assert r.status_code == 302 and r.headers["Location"].endswith("/fair/7/describe")
    assert not ctx.state["minted"] and not events and any("Choose open access" in m for m in flashed(ctx))
    ctx.post("/fair/7/describe", data={"title": "T"})
    ctx.post("/fair/7/identifier")
    assert not ctx.state["minted"]


def test_minting_creates_one_identifier_emits_once_and_names_the_licence(ctx, events):
    ctx.post("/fair/7/describe", data=VALID_FORM)
    events.clear()
    r = ctx.post("/fair/7/identifier")
    assert r.status_code == 302 and ctx.state["minted"] == [7]
    ev = next(e for e in events if e.event == "fair.identifier_minted")
    assert ev.technical == {"dataset_id": 7, "identifier": IDENT, "licence": "on_request"}
    assert check_technical(ev.event, ev.technical) == []
    events.clear()
    ctx.post("/fair/7/identifier")
    assert not [e for e in events if e.event == "fair.identifier_minted"] and ctx.state["minted"] == [7]


def test_an_open_licence_goes_into_the_minted_event(ctx, events):
    ctx.post("/fair/7/describe", data=dict(VALID_FORM, access="open", licence="CC-BY-4.0"))
    ctx.post("/fair/7/identifier")
    assert next(e for e in events if e.event == "fair.identifier_minted").technical["licence"] == "CC-BY-4.0"


def test_the_score_page_offers_the_mint_button_only_until_there_is_an_identifier(ctx):
    ctx.post("/fair/7/describe", data=VALID_FORM)
    assert 'data-guide="fair-mint"' in ctx.get("/fair/7/score").get_data(as_text=True)
    ctx.post("/fair/7/identifier")
    html = ctx.get("/fair/7/score").get_data(as_text=True)
    assert 'data-guide="fair-mint"' not in html and IDENT in html and "not a DOI" in html


# ---- landing page and exports -----------------------------------------------------------------------------------

def minted(ctx):
    ctx.post("/fair/7/describe", data=VALID_FORM)
    ctx.post("/fair/7/identifier")


def test_the_landing_page_has_the_metadata_the_json_ld_and_the_download_links(ctx):
    minted(ctx)
    r = ctx.get(f"/fair/id/{IDENT}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "PFAS in mothers" in html and "not a DOI" in html and "Only you can open this page" in html
    assert '<script type="application/ld+json">' in html and '"@type": "Dataset"' in html.replace('\\"', '"') or '"Dataset"' in html
    assert f"/fair/id/{IDENT}/datacite.xml" in html and f"/fair/id/{IDENT}/dataset.jsonld" in html


@pytest.mark.parametrize("ident", ["fairdb:short", "nope", "fairdb:" + "a" * 20, "fairdb:" + "Z" * 19 + "<"])
def test_a_malformed_identifier_is_a_404_before_any_lookup(ctx, ident):
    assert ctx.get(f"/fair/id/{ident}").status_code == 404 and ctx.get(f"/fair/id/{ident}/datacite.xml").status_code == 404


def test_another_users_identifier_looks_like_one_that_does_not_exist(ctx):
    minted(ctx)
    other = ctx.application.test_client()
    with other.session_transaction() as s:
        s["user"], s["email"] = "someone-else", "x@test.com"
    for suffix in ("", "/datacite.xml", "/dataset.jsonld"):
        assert other.get(f"/fair/id/{IDENT}{suffix}").status_code == 404
    unknown = "fairdb:" + "B" * 20
    assert ctx.get(f"/fair/id/{unknown}").status_code == 404


def test_the_exports_download_with_the_right_types_and_no_sniffing(ctx):
    minted(ctx)
    x = ctx.get(f"/fair/id/{IDENT}/datacite.xml")
    assert x.status_code == 200 and x.mimetype == "application/xml" and b"identifierType=\"local\"" in x.data
    assert x.headers["X-Content-Type-Options"] == "nosniff" and "attachment" in x.headers["Content-Disposition"]
    j = ctx.get(f"/fair/id/{IDENT}/dataset.jsonld")
    assert j.status_code == 200 and j.mimetype == "application/ld+json" and j.get_json()["@type"] == "Dataset"


def test_an_incomplete_record_cannot_be_exported_as_datacite(ctx):
    ctx.post("/fair/7/describe", data={"title": "only a title", "access": "on_request", "access_conditions": "c" * 30,
                                       "access_contact": "a@b.nl"})
    ctx.post("/fair/7/identifier")
    assert ctx.get(f"/fair/id/{IDENT}/datacite.xml").status_code == 409
    assert "not complete yet" in ctx.get(f"/fair/id/{IDENT}").get_data(as_text=True)


def test_the_public_address_comes_from_the_setting_when_it_is_well_formed(ctx, monkeypatch):
    minted(ctx)
    monkeypatch.setenv("FAIRDB_PUBLIC_URL", "https://fair.example.org/")
    assert f"https://fair.example.org/fair/id/{IDENT}" in ctx.get(f"/fair/id/{IDENT}/dataset.jsonld").get_data(as_text=True)
    monkeypatch.setenv("FAIRDB_PUBLIC_URL", "javascript:alert(1)")
    body = ctx.get(f"/fair/id/{IDENT}/dataset.jsonld").get_data(as_text=True)
    assert "javascript:" not in body and "http://localhost/fair/id/" in body


@pytest.mark.parametrize("value, configured", [
    ("https://fair.example.org", True), ("", False), ("http://localhost:5000", False), ("https://127.0.0.1", False),
    ("javascript:alert(1)", False)])
def test_only_a_set_non_local_public_address_is_passed_on_as_configured(ctx, monkeypatch, value, configured):
    minted(ctx)
    seen = []
    real = store.load_view
    monkeypatch.setattr(store, "load_view", lambda cur, ds, owner, base="", conf=False: seen.append((base, conf)) or real(cur, ds, owner, base, conf))
    monkeypatch.setenv("FAIRDB_PUBLIC_URL", value)
    assert ctx.get("/fair/7/score").status_code == 200
    assert seen[-1][1] is configured
    assert seen[-1][0] == ("https://fair.example.org" if configured else "http://localhost")


def test_the_score_page_gives_a1_half_credit_on_a_plain_install_and_full_with_a_configured_address(ctx, monkeypatch):
    import re
    minted(ctx)
    monkeypatch.delenv("FAIRDB_PUBLIC_URL", raising=False)
    plain = ctx.get("/fair/7/score").get_data(as_text=True)
    assert "FAIRDB_PUBLIC_URL" in plain and "not told its public address" in plain
    monkeypatch.setenv("FAIRDB_PUBLIC_URL", "https://fair.example.org")
    configured = ctx.get("/fair/7/score").get_data(as_text=True)
    assert "configured with" in configured and "not told its public address" not in configured
    score = lambda html: int(re.search(r'fr-score">(\d+)', html).group(1))
    assert score(configured) > score(plain)


# ---- erasure ----------------------------------------------------------------------------------------------------

def fair_hooks(hooks):
    return [h for h in hooks if getattr(h, "__module__", "") == fair_routes.__name__]


def test_both_guest_purge_hooks_are_registered_and_reach_the_store(monkeypatch):
    calls = []
    monkeypatch.setattr(store, "purge_owner_rows", lambda cur, owner: calls.append(("before", owner)))
    monkeypatch.setattr(store, "assert_owner_clear", lambda cur, owner: calls.append(("after", owner)))
    (before,), (after,) = fair_hooks(guest_module._purge_hooks), fair_hooks(guest_module._post_purge_hooks)
    before(object(), "guest-1")
    after(object(), "guest-1")
    assert calls == [("before", "guest-1"), ("after", "guest-1")]


def test_a_partial_guest_erase_raises_from_the_post_hook(monkeypatch):
    def partial(cur, owner):
        raise store.EraseIncomplete("FAIR rows remain in _fd.fair_scores")
    monkeypatch.setattr(store, "assert_owner_clear", partial)
    (after,) = fair_hooks(guest_module._post_purge_hooks)
    with pytest.raises(store.EraseIncomplete):
        after(object(), "guest-1")


def test_purge_guest_runs_the_check_after_the_datasets_are_dropped_and_a_leftover_rolls_it_all_back(monkeypatch):
    order = []

    class Cur:
        def execute(self, sql, params=()): order.append(sql.split()[0] + " " + sql.split()[2] if sql.startswith("DELETE") else sql[:20])
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class DB:
        commits = rollbacks = 0
        def cursor(self): return Cur()
        def commit(self): DB.commits += 1
        def rollback(self): DB.rollbacks += 1

    saved_pre, saved_post = list(guest_module._purge_hooks), list(guest_module._post_purge_hooks)
    guest_module._purge_hooks[:] = []
    guest_module._post_purge_hooks[:] = []
    try:
        guest_module.register_purge_hook(lambda cur, uid: order.append("pre"))
        guest_module.register_post_purge_hook(lambda cur, uid: order.append("post"))
        monkeypatch.setattr(guest_module, "drop_owned_datasets", lambda cur, uid: order.append("drop"))
        monkeypatch.setattr(guest_module, "_delete_account", lambda admin, uid: order.append("account"))
        guest_module.purge_guest(object(), DB(), "u1")
        assert [o for o in order if o in ("pre", "drop", "post", "account")] == ["pre", "drop", "post", "account"]
        guest_module._post_purge_hooks[:] = [lambda cur, uid: (_ for _ in ()).throw(store.EraseIncomplete("x"))]
        order.clear()
        with pytest.raises(store.EraseIncomplete):
            guest_module.purge_guest(object(), DB(), "u1")
        assert DB.rollbacks == 1 and "account" not in order
    finally:
        guest_module._purge_hooks[:] = saved_pre
        guest_module._post_purge_hooks[:] = saved_post
