"""Format measurement results with Excel's tie-breaking rule."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext


def format_excel(value, decimals: int) -> str:
    """Return fixed decimals, moving exact half ties away from zero."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return ""
    if not number.is_finite():
        return ""
    quantum = Decimal(1).scaleb(-decimals)
    with localcontext() as context:
        context.prec = max(context.prec, number.adjusted() + decimals + 2)
        rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
    if rounded.is_zero():
        rounded = rounded.copy_abs()
    return format(rounded, "f")


def round_measurements(table, decimals: int):
    """Round a display copy and preserve numeric columns for sorting."""
    def round_value(value):
        formatted = format_excel(value, decimals)
        return float(formatted) if formatted else float("nan")

    rounded = table.copy()
    for column in table.select_dtypes(include="floating").columns:
        rounded[column] = table[column].map(round_value)
    return rounded
