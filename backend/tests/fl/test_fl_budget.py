"""Charging every site's chain of versions for a round; no row means not allowed (fakes, no database)."""
import pytest

from src.fl import budget
from src.privacy import gdpr_store


@pytest.fixture
def ledger(monkeypatch):
    """chains: dataset id -> budget ids; budgets: id -> [total, spent]."""
    state = {"chains": {1: [1], 2: [2], 3: [3, 33], 4: []}, "budgets": {1: [10.0, 0.0], 2: [10.0, 0.0], 3: [10.0, 0.0], 33: [4.0, 0.0]}}

    def lineage(cur, ds, owner):
        return [{"dataset_id": b, "total": state["budgets"][b][0], "spent": state["budgets"][b][1],
                 "remaining": state["budgets"][b][0] - state["budgets"][b][1]} for b in state["chains"].get(ds, [])]

    def charge(cur, ds, owner, amount):
        chain = state["chains"].get(ds, [])
        if not chain:
            return []
        done = []
        for b in chain:
            t, s = state["budgets"][b]
            if s + amount > t + 1e-9:
                return None
            state["budgets"][b][1] = s + amount
            done.append(b)
        return done
    monkeypatch.setattr(gdpr_store, "lineage_budgets", lineage)
    monkeypatch.setattr(gdpr_store, "charge_budgets", charge)
    return state


def test_a_run_may_start_when_every_chain_has_enough(ledger):
    assert budget.problems(None, [1, 2], "u", 8.0) == []


def test_no_enrolled_budget_in_a_chain_means_not_allowed_with_a_plain_sentence(ledger):
    assert budget.problems(None, [1, 4], "u", 1.0) == ["Site 2: " + budget.NO_BUDGET] and "enrolled" in budget.NO_BUDGET


def test_a_chain_with_too_little_left_is_named_with_its_site_number_and_the_numbers(ledger):
    assert budget.problems(None, [1, 3], "u", 5.0) == ["Site 2: the privacy budget has 4 left and the run needs 5."]


def test_two_datasets_in_one_chain_are_one_site_not_two(ledger):
    ledger["chains"][2] = [1]
    assert any("same data" in p for p in budget.problems(None, [1, 2], "u", 1.0))


def test_a_round_is_charged_to_every_site_and_refused_when_any_site_cannot_pay_or_has_no_budget(ledger):
    assert budget.charge_round(None, [1, 2], "u", 3.0) is True
    assert ledger["budgets"][1][1] == ledger["budgets"][2][1] == 3.0
    assert budget.charge_round(None, [1, 3], "u", 5.0) is False                  # site 2's second budget (4.0) does not fit
    assert budget.charge_round(None, [1, 4], "u", 0.1) is False                  # no budget row at all: not allowed
    assert budget.charge_round(None, [], "u", 1.0) is True


def test_the_smallest_remaining_budget_over_all_chains(ledger):
    assert budget.remaining(None, [1, 3], "u") == 4.0 and budget.remaining(None, [1, 4], "u") is None


def test_every_site_is_charged_its_own_amount_and_a_smaller_site_that_pays_more_can_refuse_alone(ledger):
    assert budget.charge_round(None, [1, 2], "u", [3.0, 1.0]) is True
    assert ledger["budgets"][1][1] == 3.0 and ledger["budgets"][2][1] == 1.0
    assert budget.problems(None, [1, 2], "u", [6.0, 9.5]) == ["Site 2: the privacy budget has 9 left and the run needs 9.5."]
    assert budget.charge_round(None, [1, 2], "u", [1.0, 9.5]) is False          # site 2 cannot take 9.5: the caller rolls the round back
