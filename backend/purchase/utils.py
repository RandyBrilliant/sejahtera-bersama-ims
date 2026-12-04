from datetime import date
from decimal import Decimal

from django.utils import timezone


def next_order_code(model_class, prefix: str, day: date | None = None) -> str:
    """Sequential code per transaction day: PI-20260424-0001 / SO-20260424-0001.

    `day` is the order's transaction (invoice) date; the sequence continues per date,
    so an order dated 13 Dec created early takes -0001 and the next 13 Dec order -0002.
    """
    stem = f"{prefix}-{(day or timezone.localdate()).strftime('%Y%m%d')}"
    last = (
        model_class.objects.filter(order_code__startswith=stem)
        .order_by("-order_code")
        .values_list("order_code", flat=True)
        .first()
    )
    if not last:
        seq = 1
    else:
        try:
            seq = int(last.split("-")[-1]) + 1
        except (ValueError, IndexError):
            seq = 1
    return f"{stem}-{seq:04d}"


def recompute_order_totals(order, *, tax_amount_idr: int | None = None) -> None:
    """Recalculate subtotal/total from related lines (purchase in vs sales)."""
    lines = order.lines.all()
    if any(f.name == "product_packaging" for f in lines.model._meta.get_fields()):
        lines = lines.select_related("product_packaging")
    has_tax_field = hasattr(order, "tax_amount_idr")
    if not lines.exists():
        order.subtotal_idr = 0
        if has_tax_field:
            order.total_idr = int(tax_amount_idr or order.tax_amount_idr)
        else:
            order.total_idr = 0
        return
    sub = Decimal("0")
    for line in lines:
        if hasattr(line, "unit_cost_idr"):
            sub += Decimal(str(line.quantity)) * int(line.unit_cost_idr)
        else:
            # Sales: kg x exact per-kg price when stored, else qty x package price.
            sub += line.line_total_idr
    order.subtotal_idr = int(sub)
    if has_tax_field:
        tax = int(tax_amount_idr) if tax_amount_idr is not None else int(order.tax_amount_idr or 0)
        order.tax_amount_idr = tax
        order.total_idr = int(order.subtotal_idr) + tax
    else:
        order.total_idr = int(order.subtotal_idr)
