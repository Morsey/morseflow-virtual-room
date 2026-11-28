import pytest

from machine import Pin
from sim_bookshelf import ShelfModel

COLUMNS, ROWS = (0, 1, 2, 3, 4), (5, 6, 7, 8)
# book: (column pin, "out" row pin, "in" row pin), from the table in spec 7.3
WIRING = {
    1: (4, 5, 6), 2: (3, 5, 6), 3: (2, 5, 6), 4: (1, 5, 6), 5: (0, 5, 6),
    6: (4, 7, 8), 7: (3, 7, 8), 8: (2, 7, 8), 9: (1, 7, 8), 10: (0, 7, 8),
}


@pytest.fixture
def shelf():
    model = ShelfModel(COLUMNS, ROWS)
    for pin in COLUMNS:
        Pin(pin, Pin.OUT, value=0)
    for pin in ROWS:
        Pin(pin, Pin.IN, Pin.PULL_DOWN)
    return model


def scan():
    """The (column, row) pairs that read high, driving one column at a time."""
    closed = set()
    for column in COLUMNS:
        Pin(column).value(1)
        closed.update((column, row) for row in ROWS if Pin(row).value())
        Pin(column).value(0)
    return closed


def test_every_book_starts_in(shelf):
    assert scan() == {(column, in_row) for column, _, in_row in WIRING.values()}


@pytest.mark.parametrize("book", range(1, 11))
@pytest.mark.parametrize(
    "state, out_closed, in_closed",
    [("in", False, True), ("out", True, False),
     ("between", False, False), ("both", True, True)],
)
def test_each_book_and_state(shelf, book, state, out_closed, in_closed):
    column, out_row, in_row = WIRING[book]
    shelf.set_book(book, state)
    closed = scan()
    assert ((column, out_row) in closed) is out_closed
    assert ((column, in_row) in closed) is in_closed
    # No other book is affected.
    others = {(c, r) for n, (c, _, r) in WIRING.items() if n != book}
    assert closed - {(column, out_row), (column, in_row)} == others


def test_rows_read_low_with_no_column_driven(shelf):
    assert [Pin(row).value() for row in ROWS] == [0, 0, 0, 0]


def test_a_row_used_as_an_output_ignores_the_shelf(shelf):
    Pin(4).value(1)
    row = Pin(6, Pin.OUT, value=0)
    assert row.value() == 0
    row.init(Pin.IN, Pin.PULL_DOWN)
    assert row.value() == 1


@pytest.mark.parametrize("book, state", [(0, "in"), (11, "in"), (1, "gone")])
def test_bad_book_or_state_is_rejected(shelf, book, state):
    with pytest.raises(ValueError):
        shelf.set_book(book, state)
