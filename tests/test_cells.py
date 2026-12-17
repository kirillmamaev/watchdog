import re

import pytest

from mamaev_watchdog.cells import CELL_COUNT, CellsError, format_cells, parse_cells


def test_grid_size():
    assert CELL_COUNT == 12


def test_parse_cells_numbers_and_ranges():
    assert parse_cells(" 4, 8 ,10-12") == frozenset({4, 8, 10, 11, 12})


def test_parse_cells_duplicates_collapse():
    assert parse_cells("3,3,1-3") == frozenset({1, 2, 3})


@pytest.mark.parametrize("text", ["", "  ", "none", "NONE"])
def test_parse_cells_empty(text):
    assert parse_cells(text) == frozenset()


@pytest.mark.parametrize(
    "text,fragment", [("9,foo", "foo"), ("13", "13"), ("0", "0"), ("9-3", "9-3"), ("1-", "1-")]
)
def test_parse_cells_errors_name_the_bad_part(text, fragment):
    with pytest.raises(CellsError, match=re.escape(fragment)):
        parse_cells(text)


def test_format_cells():
    assert format_cells(frozenset({4, 8, 10, 11, 12})) == "4, 8, 10-12"


def test_format_cells_empty():
    assert format_cells(frozenset()) == "none"


def test_all_12():
    assert format_cells(parse_cells("1-12")) == "1-12"
