"""
Stok utama bookkeeping for sales orders.

Goods leave stock as soon as an order is created (status "menunggu pembayaran"), not
when the owner verifies payment. Every movement written here is linked to the order via
``ProductStockMovement.sales_order`` so the order's outstanding (net) deduction can be
recomputed from the ledger at any time:

- ``commit_sales_order_lines``  — OUT per line, sets the line's material COGS snapshot.
- ``release_sales_order_stock`` — IN that returns the order's net outstanding mass
  (on cancel, or for products whose quantity changed when lines are edited).

Stock itself changes right away, but movements are dated by the order's invoice date
(``movement_at_for_order``): an order entered on the 2nd for the 19th holds its stock from
the 2nd and shows in the ledger on the 19th. ``created_at`` keeps the real entry time.

Callers must run inside ``transaction.atomic``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from inventory.models import Product, ProductStockMovement, StockMovementType
from inventory.product_stock import KG_TO_GRAMS, tepung_mass_for_movement, weighted_moving_average
from inventory.summary import invalidate_inventory_summary_cache

ZERO = Decimal("0")


class InsufficientStockError(ValueError):
    """Raised when stok utama cannot cover an order's lines."""


def line_mass_grams(line) -> Decimal:
    return Decimal(str(line.quantity)) * Decimal(str(line.product_packaging.net_mass_kg)) * KG_TO_GRAMS


def mass_by_product(lines) -> dict[int, Decimal]:
    totals: defaultdict[int, Decimal] = defaultdict(Decimal)
    for line in lines:
        totals[line.product_packaging.product_id] += line_mass_grams(line)
    return dict(totals)


def movement_at_for_order(order, recorded_at):
    """Order's invoice date (entry date when empty) at the local time the movement was recorded."""
    day = order.invoice_date or timezone.localdate(order.created_at)
    local_time = timezone.localtime(recorded_at).time()
    return timezone.make_aware(datetime.combine(day, local_time))


def redate_sales_order_movements(order) -> None:
    """Move the order's ledger rows after its invoice date changed (stock is unaffected)."""
    movements = list(ProductStockMovement.objects.filter(sales_order=order))
    for mv in movements:
        mv.movement_at = movement_at_for_order(order, mv.created_at)
    ProductStockMovement.objects.bulk_update(movements, ["movement_at"])


def _lock_products(product_ids) -> dict[int, Product]:
    return {
        p.pk: p
        for p in Product.objects.select_for_update().filter(pk__in=product_ids).order_by("pk")
    }


def _cogs_idr(mass_grams: Decimal, cost_per_kg: Decimal) -> int:
    return int((mass_grams * cost_per_kg / KG_TO_GRAMS).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def invalidate_inventory_summary_on_commit() -> None:
    transaction.on_commit(invalidate_inventory_summary_cache)


@dataclass
class _Outstanding:
    mass: Decimal = ZERO
    tepung: Decimal = ZERO
    cost_idr: Decimal = ZERO
    packaging_ids: set = field(default_factory=set)

    @property
    def cost_per_kg(self) -> Decimal:
        if self.mass <= 0:
            return ZERO
        return self.cost_idr / self.mass * KG_TO_GRAMS


def outstanding_by_product(order) -> dict[int, _Outstanding]:
    """Net mass this order currently holds out of stock, per product (OUT minus returned IN)."""
    acc: defaultdict[int, _Outstanding] = defaultdict(_Outstanding)
    for mv in ProductStockMovement.objects.filter(sales_order=order):
        cost_per_kg = Decimal(str(mv.unit_cost_per_kg_idr or 0))
        row = acc[mv.product_id]
        if mv.movement_type == StockMovementType.OUT:
            mass = mv.mass_grams
            sign = Decimal("1")
            if mv.product_packaging_id:
                row.packaging_ids.add(mv.product_packaging_id)
        else:
            mass = mv.mass_grams + mv.bonus_mass_grams
            sign = Decimal("-1")
        row.mass += sign * mass
        row.tepung += sign * (mv.tepung_mass_grams or ZERO)
        row.cost_idr += sign * mass * cost_per_kg / KG_TO_GRAMS
    return dict(acc)


def commit_sales_order_lines(order, lines, user, *, now=None) -> None:
    """
    Take ``lines`` out of stok utama: one OUT movement per line, linked to ``order``, and
    snapshot each line's material COGS at the product's current moving-average cost.
    Raises ``InsufficientStockError`` (nothing is written) when stock is short.
    """
    lines = list(lines)
    if not lines:
        return
    now = now or timezone.now()
    need_by_product = mass_by_product(lines)
    products = _lock_products(need_by_product.keys())

    for pid, need in need_by_product.items():
        prod = products[pid]
        available = prod.remaining_mass_grams or ZERO
        if available < need:
            raise InsufficientStockError(
                f"Stok utama tidak cukup untuk varian «{prod.variant_name}»: "
                f"butuh {need.normalize():f} g, tersedia {available.normalize():f} g."
            )

    tepung_out: defaultdict[int, Decimal] = defaultdict(Decimal)
    line_tepung: dict[int, Decimal] = {}
    for line in lines:
        prod = products[line.product_packaging.product_id]
        share = tepung_mass_for_movement(
            prod,
            movement_type=StockMovementType.OUT,
            total_mass_grams=line_mass_grams(line),
            component="",
        )
        share = min(share, (prod.tepung_mass_grams or ZERO) - tepung_out[prod.pk])
        line_tepung[line.pk] = share
        tepung_out[prod.pk] += share

    for pid, need in need_by_product.items():
        prod = products[pid]
        prod.remaining_mass_grams = (prod.remaining_mass_grams or ZERO) - need
        prod.tepung_mass_grams = (prod.tepung_mass_grams or ZERO) - tepung_out[pid]
        prod.updated_by = user
        prod.save(update_fields=["remaining_mass_grams", "tepung_mass_grams", "updated_by", "updated_at"])

    for line in lines:
        packaging = line.product_packaging
        prod = products[packaging.product_id]
        mass = line_mass_grams(line)
        cost_per_kg = Decimal(str(prod.avg_cost_per_kg_idr or 0))
        line.cogs_material_idr = _cogs_idr(mass, cost_per_kg)
        line.updated_by = user
        line.save(update_fields=["cogs_material_idr", "updated_by", "updated_at"])
        ProductStockMovement.objects.create(
            product=prod,
            product_packaging=packaging,
            sales_order=order,
            movement_type=StockMovementType.OUT,
            mass_grams=mass,
            bonus_mass_grams=ZERO,
            unit_cost_per_kg_idr=cost_per_kg,
            tepung_mass_grams=line_tepung[line.pk],
            note=f"PENGIRIMAN PENJUALAN {order.order_code}",
            movement_at=movement_at_for_order(order, now),
            created_by=user,
            updated_by=user,
        )
    invalidate_inventory_summary_on_commit()


def commit_uncommitted_sales_order(order, user, *, now=None) -> bool:
    """
    Take a legacy order's lines out of stok utama if that never happened (orders created
    before stock was reserved on creation have ``stock_committed_at`` unset). Returns True
    when stock was deducted. Raises ``InsufficientStockError`` (nothing is written).
    """
    if order.stock_committed_at is not None:
        return False
    now = now or timezone.now()
    commit_sales_order_lines(
        order,
        order.lines.select_related("product_packaging__product"),
        user,
        now=now,
    )
    order.stock_committed_at = now
    order.save(update_fields=["stock_committed_at", "updated_at"])
    return True


def release_sales_order_stock(order, user, *, product_ids=None, note_prefix: str, now=None) -> None:
    """
    Return the order's outstanding mass to stok utama (all products, or only ``product_ids``)
    with one IN movement per product, at the cost it left with.
    """
    now = now or timezone.now()
    outstanding = {
        pid: row
        for pid, row in outstanding_by_product(order).items()
        if row.mass > 0 and (product_ids is None or pid in product_ids)
    }
    if not outstanding:
        return
    products = _lock_products(outstanding.keys())
    for pid, row in outstanding.items():
        prod = products[pid]
        old_mass = prod.remaining_mass_grams or ZERO
        old_avg_per_g = Decimal(str(prod.avg_cost_per_kg_idr or 0)) / KG_TO_GRAMS
        new_avg_per_g = weighted_moving_average(
            old_qty=old_mass,
            old_avg_unit_cost=old_avg_per_g,
            add_qty=row.mass,
            add_total_cost=row.cost_idr,
        )
        tepung = max(row.tepung, ZERO) if prod.tracks_tepung else ZERO
        prod.remaining_mass_grams = old_mass + row.mass
        prod.tepung_mass_grams = (prod.tepung_mass_grams or ZERO) + tepung
        prod.avg_cost_per_kg_idr = (new_avg_per_g * KG_TO_GRAMS).quantize(Decimal("0.0001"))
        prod.updated_by = user
        prod.save(
            update_fields=[
                "remaining_mass_grams",
                "tepung_mass_grams",
                "avg_cost_per_kg_idr",
                "updated_by",
                "updated_at",
            ]
        )
        ProductStockMovement.objects.create(
            product=prod,
            product_packaging_id=next(iter(row.packaging_ids)) if len(row.packaging_ids) == 1 else None,
            sales_order=order,
            movement_type=StockMovementType.IN,
            mass_grams=row.mass,
            bonus_mass_grams=ZERO,
            unit_cost_per_kg_idr=row.cost_per_kg.quantize(Decimal("0.0001")),
            tepung_mass_grams=tepung,
            note=f"{note_prefix} {order.order_code}",
            movement_at=movement_at_for_order(order, now),
            created_by=user,
            updated_by=user,
        )
    invalidate_inventory_summary_on_commit()


def resync_sales_order_stock(order, old_mass_by_product: dict[int, Decimal], new_lines, user) -> None:
    """
    After an order's lines were replaced: products whose total mass changed are returned
    and taken out again at the new quantity; unchanged products keep their movements and
    the new lines inherit the cost those movements left with.
    """
    new_lines = list(new_lines)
    new_mass = mass_by_product(new_lines)
    changed = {
        pid
        for pid in set(old_mass_by_product) | set(new_mass)
        if old_mass_by_product.get(pid, ZERO) != new_mass.get(pid, ZERO)
    }
    now = timezone.now()
    if changed:
        release_sales_order_stock(
            order, user, product_ids=changed, note_prefix="KOREKSI PENJUALAN", now=now
        )
        commit_sales_order_lines(
            order,
            [line for line in new_lines if line.product_packaging.product_id in changed],
            user,
            now=now,
        )
    unchanged_lines = [line for line in new_lines if line.product_packaging.product_id not in changed]
    if unchanged_lines:
        outstanding = outstanding_by_product(order)
        for line in unchanged_lines:
            row = outstanding.get(line.product_packaging.product_id)
            line.cogs_material_idr = _cogs_idr(line_mass_grams(line), row.cost_per_kg if row else ZERO)
            line.updated_by = user
            line.save(update_fields=["cogs_material_idr", "updated_by", "updated_at"])
