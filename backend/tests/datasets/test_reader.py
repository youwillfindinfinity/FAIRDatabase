"""reader.read_table: CSV/TSV with limits."""
import pytest

from src.datasets import reader


def write(tmp_path, text, name="f.csv"):
    p = tmp_path / name
    p.write_bytes(text.encode("utf-8"))
    return p


def test_reads_csv_and_strips_bom(tmp_path):
    p = write(tmp_path, "﻿id,a\nx,1\ny,2\n")
    header, rows = reader.read_table(p)
    assert header == ["id", "a"] and rows == [["x", "1"], ["y", "2"]]


def test_reads_tsv(tmp_path):
    header, rows = reader.read_table(write(tmp_path, "id\ta\nx\t1\n", "f.tsv"))
    assert header == ["id", "a"] and rows == [["x", "1"]]


def test_blank_lines_are_skipped(tmp_path):
    _, rows = reader.read_table(write(tmp_path, "id,a\n\nx,1\n\n"))
    assert rows == [["x", "1"]]


@pytest.mark.parametrize("text,limits,msg", [
    ("id,a\nx,1\n", dict(max_columns=1), "columns"),
    ("id,a\nx,1\ny,2\n", dict(max_rows=1), "rows"),
    ("id,a\nx,1\n", dict(max_bytes=3), "bytes"),
    ("", {}, "empty"),
    ("id,a\n", {}, "no data rows"),
    ("id\nx\n", {}, "two columns"),
    ("id,a\nx,1\ny,2\n", dict(max_cells=3), "cells"),
    ("id,a\nx,1\ny\nz,2,3\n", {}, "2 of 3 rows"),
])
def test_limits_and_shape(tmp_path, text, limits, msg):
    with pytest.raises(reader.TableError) as e:
        reader.read_table(write(tmp_path, text), **limits)
    assert msg in str(e.value)


def test_non_utf8_file_gets_the_save_as_utf8_message(tmp_path):
    p = tmp_path / "f.csv"
    p.write_bytes("id,naam\nx,Zo\xeb\n".encode("latin-1"))
    with pytest.raises(reader.TableError, match="save it as UTF-8 CSV"):
        reader.read_table(p)


def test_nul_bytes_are_refused(tmp_path):
    p = tmp_path / "f.csv"
    p.write_bytes(b"id,a\nx,1\x00\n")
    with pytest.raises(reader.TableError, match="NUL"):
        reader.read_table(p)


def test_an_oversized_field_is_a_table_error_not_a_crash(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("id,a\nx," + "y" * 200_000 + "\n", encoding="utf-8")
    with pytest.raises(reader.TableError, match="could not be read"):
        reader.read_table(p)


def test_unsupported_extension(tmp_path):
    with pytest.raises(reader.TableError):
        reader.read_table(write(tmp_path, "x", "f.xlsx"))


def test_unterminated_quote_is_a_table_error(tmp_path):
    with pytest.raises(reader.TableError, match="could not be read"):
        reader.read_table(write(tmp_path, 'id,a\nx,"unterminated\n1,2\n'))


def test_cell_cap_counts_the_real_row_width(tmp_path):
    # header has 2 columns but rows are 4 wide: 2 rows x 4 = 8 > 7 stops while reading
    with pytest.raises(reader.TableError, match="cells"):
        reader.read_table(write(tmp_path, "id,a\nx,1,2,3\ny,1,2,3\n"), max_cells=7)


def test_missing_file_is_a_table_error(tmp_path):
    with pytest.raises(reader.TableError, match="could not be opened"):
        reader.read_table(tmp_path / "nope.csv")


def test_delimiter_only_lines_are_skipped(tmp_path):
    _, rows = reader.read_table(write(tmp_path, "id,a\n,\nx,1\n,\n"))
    assert rows == [["x", "1"]]
