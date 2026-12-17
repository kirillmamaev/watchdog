"""The ignore grid: 4 columns x 3 rows, cells 1-12, left to right, top to bottom."""

GRID_COLUMNS = 4
GRID_ROWS = 3
CELL_COUNT = GRID_COLUMNS * GRID_ROWS


class CellsError(ValueError):
    """A cell list can't be parsed. The message names the bad part."""


def _number(text: str) -> int:
    if not text.isdigit():
        raise CellsError(f"'{text}' isn't a cell number")
    cell = int(text)
    if not 1 <= cell <= CELL_COUNT:
        raise CellsError(f"cell {cell} is outside 1-{CELL_COUNT}")
    return cell


def parse_cells(text: str) -> frozenset[int]:
    """'4, 8, 10-12' -> {4, 8, 10, 11, 12}. Empty or 'none' -> nothing."""
    text = text.strip()
    if not text or text.lower() == "none":
        return frozenset()
    cells: set[int] = set()
    for raw in text.split(","):
        part = raw.strip()
        if not part:
            continue
        if "-" in part:
            start_text, _, end_text = part.partition("-")
            if not start_text.strip() or not end_text.strip():
                raise CellsError(f"'{part}' isn't a full range like 10-12")
            start, end = _number(start_text.strip()), _number(end_text.strip())
            if start > end:
                raise CellsError(f"range {part} goes backwards")
            cells.update(range(start, end + 1))
        else:
            cells.add(_number(part))
    return frozenset(cells)


def format_cells(cells: frozenset[int]) -> str:
    """{4, 8, 10, 11, 12} -> '4, 8, 10-12'. Runs of 3 or more become ranges."""
    if not cells:
        return "none"
    ordered = sorted(cells)
    parts: list[str] = []
    start = prev = ordered[0]
    for cell in ordered[1:] + [None]:
        if cell is not None and cell == prev + 1:
            prev = cell
            continue
        if prev - start >= 2:
            parts.append(f"{start}-{prev}")
        else:
            parts.extend(str(c) for c in range(start, prev + 1))
        if cell is not None:
            start = prev = cell
    return ", ".join(parts)
