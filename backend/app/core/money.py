"""Money helpers. Amounts are integer paise everywhere; floats never touch money."""


def _indian_grouping(rupees: int) -> str:
    """12345678 -> '1,23,45,678' (last three digits, then groups of two)."""
    digits = str(rupees)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def format_inr(paise: int) -> str:
    """45000 -> '₹450', 107450 -> '₹1,074.50', -50000 -> '-₹500'."""
    sign = "-" if paise < 0 else ""
    rupees, rest = divmod(abs(paise), 100)
    fraction = f".{rest:02d}" if rest else ""
    return f"{sign}₹{_indian_grouping(rupees)}{fraction}"


def format_bps(bps: int) -> str:
    """Basis points as a percentage with at most one decimal: 8703 -> '87%', 9375 -> '93.8%'."""
    sign = "-" if bps < 0 else ""
    tenths = (abs(bps) + 5) // 10  # round half up to one decimal place
    whole, decimal = divmod(tenths, 10)
    return f"{sign}{whole}%" if decimal == 0 else f"{sign}{whole}.{decimal}%"
