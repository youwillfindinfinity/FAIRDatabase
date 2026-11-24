"""Files on disk: documented paths, idempotent, atomic, equal to csv_bytes; the CLI prints the paths."""
import os

import pytest

from plugins.pipeline_demo.datasets import generate
from plugins.pipeline_demo.datasets.model import GeneratedDataset, Site, SiteRef

SITES = (
    Site("Site A", "main", "pid", ("a", "b"), (("p1", "1", "2"),)),
    Site("Site B", "held_back", "pid", ("a", "b"), (("p2", "3", "4"),)),
)


@pytest.fixture
def tiny(monkeypatch):
    calls = []

    def build():
        calls.append(1)
        return GeneratedDataset("tiny", SITES)

    monkeypatch.setitem(generate.GENERATORS, "tiny", build)
    monkeypatch.setitem(generate.SITE_REFS, "tiny", (SiteRef("Site A", "main"), SiteRef("Site B", "held_back")))
    generate._verified.clear()
    return calls


@pytest.fixture
def root(tmp_path):
    return tmp_path / "files"


def test_files_appear_at_the_documented_paths_with_the_exact_bytes(tiny, root):
    paths = generate.materialise("tiny", root=root)
    assert [p.relative_to(root).as_posix() for p in paths] == ["tiny/site_a.csv", "tiny/site_b.csv"]
    for site, path in zip(SITES, paths):
        assert path.read_bytes() == generate.csv_bytes(site)


def test_a_second_run_rewrites_nothing(tiny, root):
    paths = generate.materialise("tiny", root=root)
    before = {p: p.stat().st_mtime_ns for p in paths}
    generate.materialise("tiny", root=root)
    assert {p: p.stat().st_mtime_ns for p in paths} == before


def test_a_changed_file_is_repaired(tiny, root):
    p = generate.materialise("tiny", root=root)[0]
    p.write_bytes(b"corrupt")
    generate.materialise("tiny", root=root)
    assert p.read_bytes() == generate.csv_bytes(SITES[0])


def test_no_temp_files_are_left(tiny, root):
    generate.materialise("tiny", root=root)
    assert not [n for n in os.listdir(root / "tiny") if ".tmp" in n]


def test_listing_files_never_generates_data(tiny, root, monkeypatch):
    monkeypatch.setitem(generate.GENERATORS, "tiny", lambda: pytest.fail("generated"))
    assert [p.name for _, p in generate.site_files("tiny", root=root)] == ["site_a.csv", "site_b.csv"]


def test_nothing_is_cached_after_materialising(tiny, root):
    generate.materialise("tiny", root=root)
    generate.materialise("tiny", root=root)
    assert len(tiny) == 2          # generated again each time, not kept in memory


def test_ensure_materialised_generates_once_per_process(tiny, root):
    first = generate.ensure_materialised("tiny", root=root)
    mtimes = {p: p.stat().st_mtime_ns for p in first}
    assert generate.ensure_materialised("tiny", root=root) == first
    assert len(tiny) == 1 and {p: p.stat().st_mtime_ns for p in first} == mtimes


def test_resolve_example_only_inside_the_folder(tiny, root):
    generate.materialise("tiny", root=root)
    ok = generate.resolve_example("tiny/site_a.csv", root=root)
    assert ok.is_file() and root.resolve() in ok.parents
    for bad in ["../x.csv", "/etc/passwd", "tiny/../../x.csv", "tiny/nope.csv", "tiny", "",
                "tiny/site_a.txt", "tiny/\x00.csv"]:
        with pytest.raises(ValueError):
            generate.resolve_example(bad, root=root)


def test_resolve_example_turns_a_very_long_path_into_a_value_error(tiny, root):
    generate.materialise("tiny", root=root)
    with pytest.raises(ValueError):
        generate.resolve_example("tiny/" + "a" * 5000 + ".csv", root=root)


def test_cli_prints_absolute_paths(tiny, root, monkeypatch):
    import app as app_module
    monkeypatch.setattr(generate, "DATASETS_DIR", root)
    result = app_module.create_app().test_cli_runner().invoke(args=["demo-datasets"])
    assert result.exit_code == 0, result.output
    lines = [l for l in result.output.splitlines() if l.endswith(".csv")]
    assert len(lines) >= 2 and all(os.path.isabs(l) and os.path.isfile(l) for l in lines)
