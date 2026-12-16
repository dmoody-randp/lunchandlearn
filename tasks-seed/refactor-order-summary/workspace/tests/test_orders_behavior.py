"""Characterisation tests: behaviour that MUST NOT change during the refactor."""
from orders import summarize_orders


def test_simple_order():
    r = summarize_orders(["A-1,2,10.00,"])
    assert r == {
        "lines": [{"sku": "A-1", "qty": 2, "net": 20.0}],
        "subtotal": 20.0, "discount": 0.0, "tax": 1.6, "total": 21.6, "errors": 0,
    }


def test_save10_coupon():
    r = summarize_orders(["A-1,2,10.00,SAVE10"])
    assert r["discount"] == 2.0
    assert r["lines"][0]["net"] == 18.0
    assert r["tax"] == 1.44
    assert r["total"] == 19.44


def test_bogo_coupon_is_case_insensitive():
    r = summarize_orders(["B-2,5,4.00,bogo"])
    assert r["subtotal"] == 20.0
    assert r["discount"] == 8.0  # 2 free units
    assert r["lines"][0]["net"] == 12.0


def test_blank_and_comment_lines_are_skipped_not_errors():
    r = summarize_orders(["", "   ", "# header", "A-1,1,5.00,"])
    assert r["errors"] == 0
    assert len(r["lines"]) == 1


def test_bad_lines_are_counted_and_skipped():
    r = summarize_orders([
        "A-1,1,5.00",          # wrong field count
        "A-1,x,5.00,",         # bad qty
        "A-1,1,abc,",          # bad price
        "A-1,0,5.00,",         # qty must be positive
        ",1,5.00,",            # empty sku
        "A-1,1,5.00,FREEBIE",  # unknown coupon
        "A-1,1,-5.00,",        # negative price
        "OK-1,1,5.00,",
    ])
    assert r["errors"] == 7
    assert [l["sku"] for l in r["lines"]] == ["OK-1"]
    assert r["total"] == 5.4


def test_empty_input():
    r = summarize_orders([])
    assert r == {
        "lines": [], "subtotal": 0.0, "discount": 0.0, "tax": 0.0, "total": 0.0, "errors": 0,
    }
    assert all(isinstance(r[k], float) for k in ("subtotal", "discount", "tax", "total"))


def test_mixed_order_totals():
    r = summarize_orders(["A-1,2,10.00,SAVE10", "B-2,3,2.50,", "C-3,4,1.00,BOGO"])
    assert r["subtotal"] == 31.5
    assert r["discount"] == 4.0
    assert r["tax"] == 2.2
    assert r["total"] == 29.7
