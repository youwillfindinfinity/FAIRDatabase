"""Linking questionnaires to recordings by key: exact matches only, permissions respected, scales scored as published."""
import csv
import random

import pytest

from plugins.pipeline_demo import study, study_link as sl
from plugins.pipeline_demo.tests.test_pipeline_demo_review import client  # noqa: F401
from plugins.pipeline_demo.tests.test_pipeline_demo_study import on, rec  # noqa: F401

# the worked example in Brooke (1996) prints the contributions 4 1 1 4 1 2 1 1 4 3: a sum of 22, a score of 55
SUS_55 = [c + 1 if i % 2 == 0 else 5 - c for i, c in enumerate([4, 1, 1, 4, 1, 2, 1, 1, 4, 3])]


def form(**kw):
    base = dict.fromkeys(sl.TEMPLATE, "")
    base.update(consent="yes", publish="yes", use="operated", **dict.fromkeys(sl.SUS, "3"), **dict.fromkeys(sl.UEQ, "4"))
    return {**base, **kw}


def table(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture
def run(on, tmp_path):  # noqa: F811
    c, folder = on
    for code, people, publish in (("AAAA2222", "1", "yes"), ("BBBB3333", "2", "yes"), ("CCCC4444", "3+", "yes"), ("DDDD5555", "1", "no")):
        assert c.post("/demo/study/share", json=rec(recording=code, people=people, publish=publish)).status_code == 200

    def go(forms, internal=False):
        with c.application.app_context():
            study.collect(folder, tmp_path / "col", publishable_only=not internal)
        with open(tmp_path / "q.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, sl.TEMPLATE)
            w.writeheader()
            w.writerows(forms)
        out = tmp_path / "out"
        counts = sl.link(tmp_path / "q.csv", tmp_path / "col", out, publishable_only=not internal, rng=random.Random(1))
        return counts, table(out / "linked.csv"), {int(r["row_in_questionnaire_file"]): r["reason"] for r in table(out / "problems.csv")}, out
    return go


def test_sus_and_ueq_follow_the_published_scoring():
    assert sl.sus_score(SUS_55) == 55
    assert sl.sus_score([5, 1] * 5) == 100 and sl.sus_score([1, 5] * 5) == 0 and sl.sus_score([3] * 10) == 50
    assert sl.sus_score([3] * 9 + [None]) is None
    assert sl.ueq_scores([7] * 4 + [1] * 4) == (3, -3) and sl.ueq_scores([4, 4, 4, None, 5, 5, 5, 5]) == (None, 1)


@pytest.mark.parametrize("text, key", [("AAAA2222-1", ("AAAA2222", 1)), (" aaaa 2222 \u2013 1 ", ("AAAA2222", 1)), ("AAAA2222", ("AAAA2222", None)),
                                       ("AAAA222O-1", None), ("AAAA2222-0", None), ("AAAA2222-12", None), ("Anna", None), ("", None)])
def test_a_key_is_read_without_guessing(text, key):
    assert sl.parse_key(text) == key


def test_exact_keys_are_linked_and_the_result_holds_no_key(run):
    counts, linked, problems, out = run([form(key="aaaa2222 1", **dict(zip(sl.SUS, map(str, SUS_55)))), form(key="BBBB3333-2"),
                                         form(key="CCCC4444-5"), form(), form(key="AAAA2222-1", consent="no")])
    assert counts["linked"] == 3 and counts["linked_alone"] == 1 and counts["no_key"] == 1 and counts["no_consent"] == 1 and not problems
    (alone,) = [r for r in linked if r["people"] == "1"]
    assert alone["sus"] == "55" and alone["missions_completed"] == "1" and alone["missions_opened"] == "2"
    assert alone["visible_seconds"] == "45" and alone["hints"] == "1" and alone["errors"] == "1" and alone["stop"] == "stuck"
    text = "".join(p.read_text() for p in out.glob("*.csv"))
    assert not any(code in text.upper() for code in ("AAAA2222", "BBBB3333", "CCCC4444"))
    assert len(table(out / "questionnaires.csv")) == 4


def test_every_key_that_does_not_fit_is_listed_and_not_linked(run):
    counts, linked, problems, _ = run([
        form(key="AAAA2223-1"), form(key="ZZZZ9999-1"), form(key="hello"), form(key="BBBB3333"), form(key="BBBB3333-3"),
        form(key="AAAA2222-2"), form(key="CCCC4444-1"), form(key="cccc4444-1"), form(key="DDDD5555-1")])
    assert linked == [] and counts["problems"] == 9
    assert problems == {2: "no_recording_one_character_differs", 3: "no_recording", 4: "not_a_key", 5: "number_missing",
                        6: "number_too_high", 7: "number_too_high", 8: "key_used_twice", 9: "key_used_twice", 10: "recording_not_for_publication"}


def test_two_forms_with_one_key_link_nobody_even_when_one_may_not_be_published(run):
    counts, linked, problems, _ = run([form(key="AAAA2222-1"), form(key="AAAA2222", publish="no")])
    assert not linked and problems == {2: "key_used_twice", 3: "key_used_twice"} and counts["not_for_publication"] == 1


def test_publication_needs_both_permissions(run):
    forms = [form(key="AAAA2222-1", publish=""), form(key="DDDD5555-1")]
    assert run(forms)[1] == []
    assert len(run(forms, internal=True)[1]) == 2


def test_watchers_get_no_score_and_incomplete_forms_are_counted(run):
    counts, _, _, out = run([form(use="watched"), form(sus_4=""), form(part_6="na", stuck="The plan", quote="yes"), form(need="Time")])
    assert counts["only_watched"] == 1 and counts["sus_incomplete"] == 1 and counts["sus_scored"] == 2
    assert sorted(r["sus"] for r in table(out / "questionnaires.csv")) == ["", "", "50", "50"]
    assert {(r["may_be_quoted"], r["stuck"], r["need"]) for r in table(out / "open_answers.csv")} == {("yes", "The plan", ""), ("no", "", "Time")}


@pytest.mark.parametrize("bad, where", [({"sus_3": "6"}, "row 2, column sus_3"), ({"ueq_1": "x"}, "column ueq_1"), ({"consent": "maybe"}, "column consent"),
                                        ({"use": "both"}, "column use"), ({"sus_1": "na"}, "column sus_1")])
def test_a_wrong_value_stops_the_run_and_names_the_cell(run, bad, where):
    with pytest.raises(sl.LinkError) as exc:
        run([form(**bad)])
    assert where in str(exc.value)


def test_the_command_writes_the_template_and_links(run, on, tmp_path):  # noqa: F811
    run([])
    cli = on[0].application.test_cli_runner()
    answers = tmp_path / "answers.csv"
    assert cli.invoke(args=["demo-study-link", "--template", str(answers)]).exit_code == 0
    with open(answers, "a", newline="") as fh:
        csv.DictWriter(fh, sl.TEMPLATE).writerow(form(key="AAAA2222-1"))
    done = cli.invoke(args=["demo-study-link", "--questionnaires", str(answers), "--collected", str(tmp_path / "col"), "--out", str(tmp_path / "o2")])
    assert done.exit_code == 0 and "1 linked (1 worked alone)" in done.output, done.output
    assert cli.invoke(args=["demo-study-link", "--template", str(answers)]).exit_code == 1     # never overwritten
