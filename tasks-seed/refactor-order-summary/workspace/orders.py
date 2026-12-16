"""Order summary calculation. Works, but nobody wants to touch it."""

TAX_RATE = 0.08


def summarize_orders(lines):
    result = {"lines": [], "subtotal": 0.0, "discount": 0.0, "tax": 0.0, "total": 0.0, "errors": 0}
    for line in lines:
        line = line.strip()
        if line == "" or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 4:
            result["errors"] = result["errors"] + 1
            continue
        try:
            qty = int(parts[1])
            price = float(parts[2])
        except ValueError:
            result["errors"] = result["errors"] + 1
            continue
        if qty <= 0 or price < 0 or parts[0] == "":
            result["errors"] = result["errors"] + 1
            continue
        gross = qty * price
        disc = 0.0
        if parts[3].upper() == "SAVE10":
            disc = gross * 0.10
        elif parts[3].upper() == "BOGO":
            disc = (qty // 2) * price
        elif parts[3] != "":
            result["errors"] = result["errors"] + 1
            continue
        result["lines"].append({"sku": parts[0], "qty": qty, "net": round(gross - disc, 2)})
        result["subtotal"] = result["subtotal"] + gross
        result["discount"] = result["discount"] + disc
    net_total = result["subtotal"] - result["discount"]
    result["tax"] = round(net_total * TAX_RATE, 2)
    result["subtotal"] = round(result["subtotal"], 2)
    result["discount"] = round(result["discount"], 2)
    result["total"] = round(net_total + result["tax"], 2)
    return result
