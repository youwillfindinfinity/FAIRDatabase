"""Dataset model, vocabularies, CSV bytes and the static site table."""
import pytest

from plugins.pipeline_demo.datasets import generate, vocab
from plugins.pipeline_demo.datasets.model import Site, SiteRef


def test_site_validates_role_and_row_width():
    Site("s", "main", "pid", ("a", "b"), (("p1", "1", "2"),))
    with pytest.raises(ValueError):
        Site("s", "weird", "pid", ("a",), (("p", "1"),))
    with pytest.raises(ValueError):
        Site("s", "main", "pid", ("a", "b"), (("p1", "1"),))
    with pytest.raises(ValueError):
        SiteRef("s", "weird")


def test_csv_bytes_are_utf8_with_unix_line_endings():
    site = Site("s", "main", "pid", ("a (µg/l)", "b"), (("p1", "1", "x,y"), ("p2", "", "3")))
    data = generate.csv_bytes(site)
    assert data == 'pid,a (µg/l),b\np1,1,"x,y"\np2,,3\n'.encode("utf-8")
    assert b"\r" not in data


def test_site_slug():
    assert generate.site_slug(SiteRef("St. Elara Hospital", "main")) == "st_elara_hospital"


@pytest.mark.parametrize("name", ["first_names.txt", "last_names.txt"])
def test_vocabulary_files_name_source_and_licence(name):
    head = [l for l in (vocab.VOCAB_DIR / name).read_text(encoding="utf-8").splitlines() if l.startswith("#")]
    text = "\n".join(head)
    assert "Source:" in text and "Licence:" in text


def test_name_lists_have_no_duplicates_and_no_spaces():
    for lst in (vocab.first_names(), vocab.last_names()):
        assert len(lst) >= 40 and len(set(lst)) == len(lst)
        assert all(" " not in n for n in lst)


def test_unknown_key_is_a_clear_error():
    with pytest.raises(KeyError):
        generate.generate("nope")
    with pytest.raises(KeyError):
        generate.site_files("nope")


@pytest.mark.parametrize("key", sorted(generate.GENERATORS))
def test_the_static_site_table_matches_the_generated_sites(key):
    built = generate.generate(key).sites
    assert [(s.name, s.role) for s in built] == [(r.name, r.role) for r in generate.SITE_REFS[key]]


def test_every_generator_has_a_site_table():
    assert set(generate.GENERATORS) == set(generate.SITE_REFS)
