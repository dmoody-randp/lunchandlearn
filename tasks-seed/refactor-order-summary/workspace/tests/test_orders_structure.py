"""Structure tests for the refactor: the logic must be split into named helpers."""
import ast
from pathlib import Path

import orders
import pytest


def test_parse_line_returns_fields():
    assert orders.parse_line(" A-1 , 3 , 2.50 , save10 ") == {
        "sku": "A-1", "qty": 3, "unit_price": 2.5, "coupon": "SAVE10",
    }


def test_parse_line_empty_coupon():
    assert orders.parse_line("A-1,1,5,")["coupon"] == ""


@pytest.mark.parametrize("line", [
    "A-1,1,5.00", "A-1,x,5.00,", "A-1,1,abc,", "A-1,0,5.00,", ",1,5.00,",
    "A-1,1,-1,", "A-1,1,5.00,FREEBIE",
])
def test_parse_line_raises_value_error_on_bad_input(line):
    with pytest.raises(ValueError):
        orders.parse_line(line)


def test_line_discount():
    assert orders.line_discount(2, 10.0, "SAVE10") == pytest.approx(2.0)
    assert orders.line_discount(5, 4.0, "BOGO") == pytest.approx(8.0)
    assert orders.line_discount(1, 4.0, "BOGO") == 0
    assert orders.line_discount(3, 4.0, "") == 0


def test_summarize_orders_is_short():
    tree = ast.parse(Path(orders.__file__).read_text())
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "summarize_orders")
    assert fn.end_lineno - fn.lineno + 1 <= 25, "summarize_orders should be <= 25 lines"
