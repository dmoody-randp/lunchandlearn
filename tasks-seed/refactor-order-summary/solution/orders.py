"""Order summary calculation, split into small helpers."""

TAX_RATE = 0.08
COUPONS = {"", "SAVE10", "BOGO"}


def parse_line(line):
    """Parse ``sku,qty,unit_price,coupon`` into a dict; raise ValueError if invalid."""
    parts = [p.strip() for p in line.split(",")]
    if len(parts) != 4:
        raise ValueError(f"expected 4 fields, got {len(parts)}")
    sku, qty_text, price_text, coupon = parts
    qty = int(qty_text)
    unit_price = float(price_text)
    coupon = coupon.upper()
    if not sku:
        raise ValueError("empty sku")
    if qty <= 0:
        raise ValueError("qty must be positive")
    if unit_price < 0:
        raise ValueError("price must not be negative")
    if coupon not in COUPONS:
        raise ValueError(f"unknown coupon {coupon!r}")
    return {"sku": sku, "qty": qty, "unit_price": unit_price, "coupon": coupon}


def line_discount(qty, unit_price, coupon):
    """Discount amount for one order line."""
    if coupon == "SAVE10":
        return qty * unit_price * 0.10
    if coupon == "BOGO":
        return (qty // 2) * unit_price
    return 0.0


def _is_data_line(line):
    return bool(line) and not line.startswith("#")


def summarize_orders(lines):
    entries, errors = [], 0
    for raw in (line.strip() for line in lines):
        if not _is_data_line(raw):
            continue
        try:
            entries.append(parse_line(raw))
        except ValueError:
            errors += 1
    subtotal = sum((e["qty"] * e["unit_price"] for e in entries), 0.0)
    discounts = [line_discount(e["qty"], e["unit_price"], e["coupon"]) for e in entries]
    discount = sum(discounts, 0.0)
    tax = round((subtotal - discount) * TAX_RATE, 2)
    return {
        "lines": [
            {"sku": e["sku"], "qty": e["qty"],
             "net": round(e["qty"] * e["unit_price"] - d, 2)}
            for e, d in zip(entries, discounts)
        ],
        "subtotal": round(subtotal, 2),
        "discount": round(discount, 2),
        "tax": tax,
        "total": round(subtotal - discount + tax, 2),
        "errors": errors,
    }
