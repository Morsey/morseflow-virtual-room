"""Models the bookshelf's reed-switch matrix on the fake pins (spec 7.3).

Simulator only. Each book has an "in" and an "out" switch. A switch connects one
column pin to one row pin, so a row reads high only while its column is driven
high and the switch is closed.
"""

from machine import Pin

# Which switches are closed for each state: (in switch, out switch).
STATES = {
    "in": (True, False),
    "out": (False, True),
    "between": (False, False),
    "both": (True, True),
}
BOOKS = range(1, 11)


class ShelfModel:
    def __init__(self, column_pins=(0, 1, 2, 3, 4), row_pins=(5, 6, 7, 8)):
        self.column_pins = tuple(column_pins)
        # The real shelf starts with every book in.
        self.books = {book: "in" for book in BOOKS}
        for row_index, pin in enumerate(row_pins):
            # The default argument fixes this row's number inside the function.
            Pin(pin).sim_drive(lambda row=row_index: self._row_level(row))

    def set_book(self, book, state):
        if book not in self.books:
            raise ValueError("book must be 1 to 10, not {!r}".format(book))
        if state not in STATES:
            raise ValueError("unknown book state {!r}".format(state))
        self.books[book] = state

    def _row_level(self, row_index):
        # Rows are: shelf 1 out, shelf 1 in, shelf 2 out, shelf 2 in.
        shelf, is_in_row = divmod(row_index, 2)
        for column_index, column_pin in enumerate(self.column_pins):
            if not Pin(column_pin).value():
                continue
            # Books are numbered against the columns: book 1 is in column 4.
            book = (5 if shelf == 0 else 10) - column_index
            in_closed, out_closed = STATES[self.books[book]]
            if in_closed if is_in_row else out_closed:
                return 1
        return 0
