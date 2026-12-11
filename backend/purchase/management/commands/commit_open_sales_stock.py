"""
Deduct stok utama for open sales orders that were created before stock was reserved on
order creation (``stock_committed_at`` unset). Idempotent: committed orders are skipped.

    python manage.py commit_open_sales_stock [--dry-run]
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from purchase.models import OrderStatus, SalesOrder
from purchase.sales_stock import InsufficientStockError, commit_uncommitted_sales_order

OPEN_STATUSES = (
    OrderStatus.DRAFT,
    OrderStatus.SUBMITTED,
    OrderStatus.AWAITING_PAYMENT,
    OrderStatus.PAYMENT_PROOF_UPLOADED,
)


class Command(BaseCommand):
    help = "Deduct stock for open sales orders whose stock was never committed."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List orders without changing stock.")

    def handle(self, *args, dry_run=False, **options):
        pending = SalesOrder.objects.filter(
            status__in=OPEN_STATUSES, stock_committed_at__isnull=True
        ).order_by("created_at", "pk")
        committed = skipped = 0
        for order_id, code in pending.values_list("pk", "order_code"):
            if dry_run:
                self.stdout.write(f"would commit {code}")
                continue
            try:
                with transaction.atomic():
                    order = SalesOrder.objects.select_for_update().get(pk=order_id)
                    if commit_uncommitted_sales_order(order, order.created_by):
                        committed += 1
                        self.stdout.write(self.style.SUCCESS(f"committed {code}"))
            except InsufficientStockError as exc:
                skipped += 1
                self.stdout.write(self.style.WARNING(f"skipped {code}: {exc}"))
        if not dry_run:
            self.stdout.write(f"Sales stock backfill: {committed} committed, {skipped} skipped (stok kurang).")
