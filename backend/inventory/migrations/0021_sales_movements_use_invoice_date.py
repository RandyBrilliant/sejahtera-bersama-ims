from datetime import datetime

from django.db import migrations
from django.db.models import F
from django.utils import timezone

BATCH_SIZE = 500


def use_invoice_date(apps, schema_editor):
    """
    Date sales movements by their order's invoice date instead of when the row was written,
    so old orders whose stock was deducted later appear in the month they were sold.
    Only ``movement_at`` changes; ``created_at`` still tells when the row was written.
    """
    ProductStockMovement = apps.get_model("inventory", "ProductStockMovement")
    batch = []
    for mv in (
        ProductStockMovement.objects.filter(sales_order__isnull=False)
        .select_related("sales_order")
        .iterator(chunk_size=BATCH_SIZE)
    ):
        order = mv.sales_order
        day = order.invoice_date or timezone.localdate(order.created_at)
        local_time = timezone.localtime(mv.created_at).time()
        mv.movement_at = timezone.make_aware(datetime.combine(day, local_time))
        batch.append(mv)
        if len(batch) >= BATCH_SIZE:
            ProductStockMovement.objects.bulk_update(batch, ["movement_at"])
            batch = []
    if batch:
        ProductStockMovement.objects.bulk_update(batch, ["movement_at"])


def use_recorded_time(apps, schema_editor):
    ProductStockMovement = apps.get_model("inventory", "ProductStockMovement")
    ProductStockMovement.objects.filter(sales_order__isnull=False).update(movement_at=F("created_at"))


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0020_backfill_stock_movement_order_links"),
        ("purchase", "0018_salesorder_stock_committed_at"),
    ]

    operations = [
        migrations.RunPython(use_invoice_date, use_recorded_time),
    ]
